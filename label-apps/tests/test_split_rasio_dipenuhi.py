"""
Rasio yang diminta di wizard harus DIDEKATI, bukan cuma diterangkan.

MASALAHNYA

Pembagian sesi di `_bagikan` memilih grup tanpa tahu isi gambarnya. Sesudah
itu pemeriksaan sidik jari mencabut setiap gambar valid/test yang ternyata
kembaran gambar di train. Dua tahap itu benar sendiri-sendiri, tapi
gabungannya tidak pernah membereskan akibatnya.

Terukur pada projek coca-cola, 35.874 gambar, diminta 80:10:10: yang terjadi
99,1 : 0,4 : 0,4. Pencabutan kembaran hanya menyatakan "sesi INI kembaran
train" -- bukan "tidak ada sesi lain yang bisa dipakai". Sesi lain itu tidak
pernah dicari, dan layar menerangkan selisihnya dengan satu kalimat tetap
tentang augmentasi, yang pada angka gambar SUMBER tidak berlaku sama sekali.

Yang diuji di sini: pengisian ulang mencari sesi itu, dan menolaknya kalau
memindahkannya akan menambah kebocoran atau mencabut kelas terakhir train.
"""
from collections import Counter

import numpy as np

from app.services import export, split


class _Nama(str):
    @property
    def name(self) -> str:
        return str(self)


def _butir(nama: str, *label: str) -> dict:
    return {"img": _Nama(nama), "shapes": [{"label": x} for x in label]}


def _sidik(nilai: int) -> np.ndarray:
    """Sidik jari terkemas: `nilai` byte pertama berbeda dari nol."""
    a = np.zeros(split.BIT_HASH // 8, dtype=np.uint8)
    a[:nilai] = 0xFF
    return a


def _acak(biji: int) -> np.ndarray:
    r = np.random.default_rng(biji)
    return r.integers(0, 256, split.BIT_HASH // 8, dtype=np.uint8)


# ------------------------------------------------------------------
# toleransinya satu angka, dipakai bersama
# ------------------------------------------------------------------

def test_toleransi_dipakai_bersama_penilai_dan_pemerbaiki():
    """Yang menilai dan yang memperbaiki memakai ambang yang sama persis.

    Kalau berbeda, sistemnya bisa berhenti memperbaiki persis sebelum
    berhenti mengeluh (mengeluh tanpa henti) atau sesudahnya (bekerja tanpa
    ada yang memintanya).
    """
    assert split.toleransi_rasio is export.toleransi_rasio


def test_toleransi_tidak_memberi_porsi_besar_kelonggaran_besar():
    """train 80% yang jadi 98% harus dikeluhkan.

    Rumus "seperempat dari porsi yang diminta" memberi train kelonggaran 20
    poin persen, jadi 18 poin meleset lolos tanpa sepatah kata. Itu justru
    kasus yang paling parah yang pernah terukur.
    """
    assert export.toleransi_rasio(0.8) <= 0.06
    assert abs(0.98 - 0.80) > export.toleransi_rasio(0.8)


def test_toleransi_tidak_mengeluhkan_yang_wajar():
    """Sesi tidak boleh dipecah, jadi rasio tidak mungkin pas."""
    assert abs(0.09 - 0.10) < export.toleransi_rasio(0.10)


# ------------------------------------------------------------------
# bandingkan_rasio: angkanya dan sebabnya
# ------------------------------------------------------------------

def test_banding_menyebut_angka_nyata_dan_yang_diminta():
    b = export.bandingkan_rasio((0.8, 0.1, 0.1),
                                {"train": 35039, "valid": 692, "test": 34})
    assert b["meleset"] == ["train", "valid", "test"]
    assert "98,0%" in b["pesan"] and "diminta 80%" in b["pesan"]
    assert "1,9%" in b["pesan"]


def test_banding_menyebut_sebab_dari_rencana_bukan_augmentasi():
    """Sebabnya diambil dari rencana yang mencatatnya, bukan ditebak."""
    b = export.bandingkan_rasio(
        (0.8, 0.1, 0.1), {"train": 35559, "valid": 159, "test": 156},
        {"dipindah": {"valid": 4738, "test": 4379}})
    assert "4738" in b["pesan"] and "kembaran" in b["pesan"]
    assert "augmentasi" not in b["pesan"]


def test_banding_diam_kalau_rasionya_mendekati():
    b = export.bandingkan_rasio((0.8, 0.1, 0.1),
                                {"train": 820, "valid": 90, "test": 90})
    assert b["meleset"] == [] and b["pesan"] == ""


def test_banding_tahan_dataset_kosong():
    b = export.bandingkan_rasio((0.8, 0.1, 0.1),
                                {"train": 0, "valid": 0, "test": 0})
    assert b["nyata"] == {"train": 0.0, "valid": 0.0, "test": 0.0}


# ------------------------------------------------------------------
# isi_ulang_rasio: yang dipindahkan dan yang ditolak
# ------------------------------------------------------------------

def _dunia(n_grup: int, besar: int = 10):
    """n_grup sesi yang saling JAUH, semuanya di train."""
    grup = [list(range(gi * besar, (gi + 1) * besar)) for gi in range(n_grup)]
    sidik = {}
    for gi, g in enumerate(grup):
        dasar = _acak(gi + 1)
        for i in g:
            sidik[i] = dasar
    kelas = [Counter({"a": 1}) for _ in range(n_grup * besar)]
    hasil = {"train": [i for g in grup for i in g], "valid": [], "test": []}
    return hasil, sidik, grup, kelas


def test_mengisi_valid_dan_test_sampai_mendekati_rasio():
    hasil, sidik, grup, kelas = _dunia(20)      # 200 gambar, 20 sesi
    lap = split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1),
                                ambang=8)
    n = 200
    assert lap["valid"] > 0 and lap["test"] > 0
    for s, minta in (("valid", 0.1), ("test", 0.1)):
        nyata = len(hasil[s]) / n
        assert abs(nyata - minta) <= export.toleransi_rasio(minta), (s, nyata)
    assert len(hasil["train"]) + len(hasil["valid"]) + len(hasil["test"]) == n


def test_tidak_pernah_memecah_sesi():
    hasil, sidik, grup, kelas = _dunia(20)
    split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1), ambang=8)
    di = {i: s for s in split.SPLIT for i in hasil[s]}
    for g in grup:
        assert len({di[i] for i in g}) == 1


def test_sesi_yang_kembaran_train_ditolak():
    """Pengisian ulang tidak boleh menambah kebocoran sedikit pun."""
    besar = 10
    grup = [list(range(gi * besar, (gi + 1) * besar)) for gi in range(20)]
    sama = _sidik(1)
    sidik = {i: sama for g in grup for i in g}   # SEMUANYA kembaran
    kelas = [Counter({"a": 1}) for _ in range(200)]
    hasil = {"train": [i for g in grup for i in g], "valid": [], "test": []}
    lap = split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1),
                                ambang=8)
    assert lap["valid"] == 0 and lap["test"] == 0
    # Seluruh 20 sesi diperiksa, bukan sebagiannya: laporan "tidak ada sesi
    # yang bebas kembaran" tidak boleh diucapkan atas data yang belum dilihat.
    # Di dunia sekecil ini semuanya masuk satu petak, jadi yang menangkapnya
    # pemeriksaan pamungkas antar-calon, bukan penyaringannya.
    assert lap["calon"] == 20 and lap["tolak_kembar"] == 20
    assert len(hasil["train"]) == 200


def test_kelas_terakhir_train_tidak_dicabut():
    """Kelas yang hilang dari train lebih merusak daripada rasio meleset."""
    hasil, sidik, grup, kelas = _dunia(20)
    # Sesi 0 satu-satunya pemilik kelas "jarang".
    for i in grup[0]:
        kelas[i] = Counter({"jarang": 1})
    split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1), ambang=8)
    punya = Counter()
    for i in hasil["train"]:
        punya.update(kelas[i])
    assert punya["jarang"] > 0


def test_sesi_yang_sebagian_sudah_di_valid_dilewati():
    hasil, sidik, grup, kelas = _dunia(20)
    # Sesi 3 terbelah: satu gambarnya sudah di valid.
    pindah = grup[3][0]
    hasil["train"].remove(pindah)
    hasil["valid"].append(pindah)
    lap = split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1),
                                ambang=8)
    assert lap["calon"] == 19
    di = {i: s for s in split.SPLIT for i in hasil[s]}
    assert di[pindah] == "valid"
    assert all(di[i] == "train" for i in grup[3][1:])


def test_sidik_yang_tak_terbaca_ditolak_bukan_dipercaya():
    """Tidak terperiksa bukan sama dengan aman.

    Tiap sesi di sini kehilangan satu sidik jari, jadi setiap calon memang
    calon yang tak bisa diverifikasi. Tanpa itu ujinya lulus sendiri: sesi
    yang kebetulan tak pernah dicoba juga "tidak dipindahkan". Penolakannya
    terjadi SEBELUM penyaringan, jadi tak satu pun sampai tahap percobaan.
    """
    hasil, sidik, grup, kelas = _dunia(20)
    for g in grup:
        sidik.pop(g[0])
    lap = split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1),
                                ambang=8)
    assert lap["valid"] == 0 and lap["test"] == 0
    assert lap["tolak_sidik"] == 20 and lap["dicoba"] == 0
    assert len(hasil["train"]) == 200


def test_tidak_mengisi_split_yang_rasionya_nol():
    hasil, sidik, grup, kelas = _dunia(20)
    lap = split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.9, 0.1, 0.0),
                                ambang=8)
    assert lap["test"] == 0 and hasil["test"] == []


def test_tidak_melewati_target():
    """Kelebihan juga meleset: isinya tidak boleh membengkak jauh."""
    hasil, sidik, grup, kelas = _dunia(20)
    split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1), ambang=8)
    assert len(hasil["valid"]) <= 0.1 * 200 + 10
    assert len(hasil["test"]) <= 0.1 * 200 + 10


def test_tidak_bekerja_kalau_rasionya_sudah_dekat():
    besar = 10
    grup = [list(range(gi * besar, (gi + 1) * besar)) for gi in range(10)]
    sidik = {i: _acak(gi + 1) for gi, g in enumerate(grup) for i in g}
    kelas = [Counter({"a": 1}) for _ in range(100)]
    hasil = {"train": [i for g in grup[:8] for i in g],
             "valid": list(grup[8]), "test": list(grup[9])}
    lap = split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1),
                                ambang=8)
    assert lap["dicoba"] == 0 and lap["valid"] == 0 and lap["test"] == 0


# ------------------------------------------------------------------
# penyaringan: menyeluruh, dan tidak pernah meloloskan kembaran
# ------------------------------------------------------------------

def test_penyaringan_memeriksa_seluruh_calon_lintas_petak():
    """Jatah tidak boleh membuat sebagian data tak terperiksa.

    Rancangan pertama memeriksa sesi satu-satu dengan jatah 400 percobaan.
    Pada coca-cola jatah itu habis sesudah menyentuh 400 dari 5.966 sesi, dan
    laporannya tetap menyimpulkan tak ada sesi yang bebas kembaran -- atas 94%
    data yang belum dilihat.
    """
    besar = 10
    grup = [list(range(gi * besar, (gi + 1) * besar)) for gi in range(60)]
    sama = _sidik(1)
    sidik = {i: sama for g in grup for i in g}
    kelas = [Counter({"a": 1}) for _ in range(600)]
    hasil = {"train": [i for g in grup for i in g], "valid": [], "test": []}
    lap = split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1),
                                ambang=8)
    assert lap["calon"] == 60
    assert lap["valid"] == 0 and lap["test"] == 0
    assert len(hasil["train"]) == 600


def test_penyaringan_berpetak_tidak_meloloskan_kembaran():
    """Petak kecil memaksa jalur berpetaknya benar-benar dipakai.

    Dengan `per_petak` sebesar datasetnya, seluruh calon masuk satu petak dan
    penyaringan jadi tak berbuat apa-apa -- yang diuji cuma pemeriksaan
    pamungkasnya. Di sini petaknya dibuat 25 gambar, jadi sesi yang kembaran
    dengan sesi di petak LAIN harus tertangkap oleh penyaringan.
    """
    besar = 5
    grup = [list(range(gi * besar, (gi + 1) * besar)) for gi in range(20)]
    sidik = {}
    for gi, g in enumerate(grup):
        # Sesi 0 dan 19 kembaran, dan jauh di petak yang berbeda.
        dasar = _acak(1) if gi in (0, 19) else _acak(gi + 10)
        for i in g:
            sidik[i] = dasar
    bersih, _ = split._calon_bersih(
        [i for g in grup for i in g], sidik, grup, list(range(20)),
        ambang=8, per_petak=25)
    assert 0 not in bersih and 19 not in bersih
    assert len(bersih) == 18


def test_yang_dipindahkan_tidak_punya_kembaran_di_train():
    """Syarat yang tidak boleh dilanggar apa pun jadinya rasionya."""
    besar = 5
    grup = [list(range(gi * besar, (gi + 1) * besar)) for gi in range(40)]
    sidik = {}
    for gi, g in enumerate(grup):
        # Separuh sesi berpasangan kembaran dengan sesi lain.
        dasar = _acak((gi // 2) + 1) if gi < 20 else _acak(gi + 100)
        for i in g:
            sidik[i] = dasar
    kelas = [Counter({"a": 1}) for _ in range(200)]
    hasil = {"train": [i for g in grup for i in g], "valid": [], "test": []}
    split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1),
                          ambang=8)
    acuan = {i: sidik[i] for i in hasil["train"]}
    for s in ("valid", "test"):
        uji = {i: sidik[i] for i in hasil[s]}
        assert not split.cari_kembar(acuan, uji, 8), s


# ------------------------------------------------------------------
# filter sumber: sebab yang sebelumnya tak pernah disebut
# ------------------------------------------------------------------

def test_filter_sumber_disebut_sebagai_sebab():
    """Rencana dijalankan atas seluruh dataset, filter dipilih sesudahnya.

    Keduanya memang dipisah: pembelahan membaca isi tiap gambar dan memakan
    menit-menit CPU, jadi tidak bisa diulang tiap kali filter diubah. Tapi
    akibatnya porsi yang tersisa bergeser dari rencana, dan pergeseran itu
    tidak pernah disebut di layar mana pun.
    """
    b = export.bandingkan_rasio((0.8, 0.1, 0.1),
                                {"train": 900, "valid": 50, "test": 50},
                                {"n_sesi": 400}, disaring=1200)
    assert "filter sumber membuang 1200 gambar" in b["pesan"]
    assert "Jalankan pembelahan ulang" in b["pesan"]


def test_kembaran_tetap_sebab_yang_lebih_kuat_daripada_filter():
    """Kalau dua-duanya terjadi, yang disebut yang paling menerangkan."""
    b = export.bandingkan_rasio(
        (0.8, 0.1, 0.1), {"train": 900, "valid": 50, "test": 50},
        {"dipindah": {"valid": 4000, "test": 3000}, "n_sesi": 400},
        disaring=1200)
    assert "kembaran" in b["pesan"]


def test_filter_tanpa_rencana_tidak_menyalahkan_rencana():
    """Tanpa pembelahan anti-bocor tidak ada rencana yang bisa bergeser."""
    b = export.bandingkan_rasio((0.8, 0.1, 0.1),
                                {"train": 900, "valid": 50, "test": 50},
                                None, disaring=1200)
    assert "filter sumber" not in b["pesan"]
    assert "pembelahan" not in b["pesan"]


# ------------------------------------------------------------------
# sesi mana yang dipulangkan: yang paling menolong, bukan asal ukuran
# ------------------------------------------------------------------

def test_mendahulukan_sesi_yang_menambah_kelas_yang_belum_ada():
    """Valid yang tak memuat sebuah kelas membuat AP kelas itu tak terdefinisi.

    mAP lalu dihitung TANPA kelas itu dan angkanya tampak wajar, padahal ada
    yang sama sekali tidak terukur. Jadi sesi yang membawa kelas yang belum
    ada di tujuan lebih berharga daripada sesi yang cuma menambah jumlah.
    """
    besar = 10
    grup = [list(range(gi * besar, (gi + 1) * besar)) for gi in range(20)]
    sidik = {}
    for gi, g in enumerate(grup):
        dasar = _acak(gi + 1)
        for i in g:
            sidik[i] = dasar
    kelas = [Counter({"umum": 1}) for _ in range(200)]
    # Satu sesi, dan hanya satu, membawa kelas "langka".
    for i in grup[7]:
        kelas[i] = Counter({"langka": 1})
    # Ditaruh di train supaya "langka" tidak hilang dari train kalau grup 7
    # pindah: syarat kelas terakhir train tidak boleh dilanggar.
    kelas[grup[0][0]] = Counter({"langka": 1})
    hasil = {"train": [i for g in grup for i in g], "valid": [], "test": []}
    split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1),
                          ambang=8)
    isi_valid = Counter()
    for i in hasil["valid"]:
        isi_valid.update(kelas[i])
    assert isi_valid["langka"] > 0


def test_cakupan_kelas_tidak_mengalahkan_syarat_kembaran():
    """Kelas yang menolong pun tidak boleh masuk kalau ia kembaran train."""
    besar = 10
    grup = [list(range(gi * besar, (gi + 1) * besar)) for gi in range(20)]
    sidik = {}
    for gi, g in enumerate(grup):
        # Grup 7 kembaran grup 0, dan grup 0 tetap di train.
        dasar = _acak(1) if gi in (0, 7) else _acak(gi + 10)
        for i in g:
            sidik[i] = dasar
    kelas = [Counter({"umum": 1}) for _ in range(200)]
    for i in grup[7]:
        kelas[i] = Counter({"langka": 1})
    kelas[grup[0][0]] = Counter({"langka": 1})
    hasil = {"train": [i for g in grup for i in g], "valid": [], "test": []}
    split.isi_ulang_rasio(hasil, sidik, grup, kelas, (0.8, 0.1, 0.1),
                          ambang=8)
    di = {i: s for s in split.SPLIT for i in hasil[s]}
    assert all(di[i] == "train" for i in grup[7])


# ======================================================================
# KUOTA ADALAH BATAS, BUKAN CUMA TIMBANGAN
# ======================================================================
#
# `penalti()` menilai ukuran dan komposisi kelas dalam satu angka. Suku
# ukuran dinormalkan oleh kuota, jadi di kolam besar satu sesi kecil
# hampir tidak menggesernya, sementara suku komposisi bisa bergeser
# ratusan kali lebih besar. Hasilnya komposisi menang di setiap keputusan
# dan ukuran tidak ikut dihitung.
#
# Terukur pada kolam utama coca-cola (5.610 sesi, 34.367 gambar, diminta
# 80:10:10): dengan suku komposisi 73,62 : 13,71 : 12,66, tanpa suku itu
# 79,93 : 10,07 : 10,00. Enam poin diambil dari train.

def _kolam_komposisi_beragam(n_grup=3000, besar=8):
    """Sesi yang komposisi kelasnya sangat berbeda-beda, dan BANYAK.

    Inilah bentuk kolam yang membuat suku komposisi mendominasi: tiap sesi
    membawa campuran kelas yang lain, jadi selalu ada sesi yang "memperbaiki"
    komposisi sebuah split, berapa pun penuhnya split itu.

    Banyaknya sesi ikut menentukan dan tidak boleh dikecilkan demi uji yang
    cepat. Suku ukuran dinormalkan oleh kuota, jadi makin besar kolamnya
    makin kecil pengaruh satu sesi terhadap suku itu, sementara pengaruhnya
    terhadap suku komposisi tidak mengecil. Pada 400 sesi kode lama cuma
    melewati kuota valid 12 gambar; pada ukuran kolam yang sebenarnya ia
    meleset enam poin persen. Uji yang terlalu kecil akan hijau di kode yang
    rusak maupun yang sudah benar, dan itu tidak membuktikan apa pun.
    """
    from collections import Counter as C
    rng = np.random.default_rng(3)
    grup, kc = [], []
    j = 0
    for gi in range(n_grup):
        n = int(rng.integers(2, besar + 1))
        grup.append(list(range(j, j + n)))
        j += n
        c = C()
        for _ in range(n):
            c[f"k{int(rng.integers(0, 12))}"] += int(rng.integers(1, 4))
        kc.append(c)
    return grup, kc


def _porsi(hasil):
    n = {s: len(hasil[s]) for s in split.SPLIT}
    tot = sum(n.values()) or 1
    return {s: n[s] / tot for s in split.SPLIT}


def test_kuota_tidak_dilewati_lebih_dari_satu_sesi():
    """Invarian yang dijamin perubahan ini, dan satu-satunya yang bisa
    dijamin: sesi tidak boleh dipecah, jadi grup yang melewati garis penuh
    tetap diterima utuh. Kelebihannya tidak boleh lebih dari itu."""
    grup, kc = _kolam_komposisi_beragam()
    rasio = (0.8, 0.1, 0.1)
    hasil = split._bagikan_kolam(grup, kc, rasio)
    total = sum(len(g) for g in grup)
    maks_grup = max(len(g) for g in grup)
    for si, s in enumerate(("valid", "test")):
        lebih = len(hasil[s]) - rasio[split.SPLIT.index(s)] * total
        assert lebih <= maks_grup, (
            f"{s} melewati kuotanya {lebih:.0f} gambar, padahal sesi "
            f"terbesar cuma {maks_grup} gambar")


def test_komposisi_kelas_tidak_lagi_memakan_porsi_train():
    """Komposisi tetap memilih sesi MANA, tapi tidak lagi menentukan BERAPA."""
    grup, kc = _kolam_komposisi_beragam()
    rasio = (0.8, 0.1, 0.1)
    dengan = _porsi(split._bagikan_kolam(grup, kc, rasio))
    for si, s in enumerate(split.SPLIT):
        assert abs(dengan[s] - rasio[si]) <= split.toleransi_rasio(rasio[si]), \
            f"{s} {100 * dengan[s]:.1f}% dari {100 * rasio[si]:.0f}%: {dengan}"


def test_pertimbangan_kelas_tidak_dimatikan():
    """Jangan sampai batas kuota ini membuat kelas menumpuk di satu sisi.

    Perlindungan yang diperbaiki harus tetap bekerja, bukan ditukar dengan
    rasio yang rapi.
    """
    grup, kc = _kolam_komposisi_beragam()
    hasil = split._bagikan_kolam(grup, kc, (0.8, 0.1, 0.1))
    semua = set()
    for c in kc:
        semua |= {k for k, v in c.items() if v > 0}
    for s in split.SPLIT:
        punya = set()
        for i in hasil[s]:
            for gi, g in enumerate(grup):
                if i in g:
                    punya |= {k for k, v in kc[gi].items() if v > 0}
                    break
        assert punya == semua, f"{s} kehilangan kelas {sorted(semua - punya)}"


def test_kolam_kecil_tetap_terbagi_bertiga():
    """Kuota 0,3 gambar pada kolam tiga sesi: batasnya tidak boleh membuat
    dua split kosong hanya karena sesi pertama sudah melewati kuota."""
    from collections import Counter as C
    grup = [[0, 1, 2, 3], [4, 5], [6]]
    kc = [C({"a": 2, "b": 1}), C({"a": 1, "b": 1}), C({"a": 1, "b": 1})]
    hasil = split._bagikan_kolam(grup, kc, (0.8, 0.1, 0.1))
    for s in split.SPLIT:
        assert hasil[s], f"{s} kosong: {hasil}"
