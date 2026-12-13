"""
Tiap kelas harus muncul di tiap split yang diminta.

MASALAHNYA

Komposisi kelas sudah ikut dinilai `penalti()`, tapi itu dorongan LUNAK: ia
menimbang selisih proporsi, dan selisih untuk kelas kecil hampir tidak terasa
di samping selisih ukuran split. Jadi kelas kecil bisa habis di satu sisi
tanpa satu pun langkah yang melanggar aturan.

Terukur pada projek coca-cola: valid tidak memuat satu pun `pet_coca-cola`,
kelas yang justru jadi nama projeknya. AP kelas itu tidak terdefinisi, jadi
mAP dihitung TANPA dia dan angkanya tampak wajar. Tidak ada yang kelihatan
salah dari layar.

Batas kerasnya tetap ada dan tidak boleh disembunyikan: sesi tidak boleh
dipecah, jadi kelas yang hanya ada di satu sesi mustahil muncul di tiga
split. Yang wajib dilakukan sistem adalah MENGATAKANNYA, berikut jumlah sesi
kelas itu, sebab itulah angka yang bisa ditindaklanjuti.
"""
from collections import Counter

from app.services import split


class _Nama(str):
    @property
    def name(self) -> str:
        return str(self)


def _butir(nama: str, *label: str) -> dict:
    return {"img": _Nama(nama), "shapes": [{"label": x} for x in label]}


def _sesi(no: int, n: int, *label: str) -> list[dict]:
    """Satu sesi pemotretan: n gambar dengan stempel menit yang SAMA.

    Stempelnya ditulis lengkap (tanggal + jam + menit + detik) supaya
    `_stempel` benar-benar mengenalinya. Versi pertama uji ini memakai
    `foto_093900-000_x.jpg`: tanggalnya tidak ada, jadi tiap gambar jadi
    sesinya sendiri dan "satu sesi" yang mau diuji sebenarnya 12 sesi.
    """
    jam, menit = 8 + no // 60, no % 60
    return [_butir(f"foto_20261207_{jam:02d}{menit:02d}00_{i:03d}.jpg", *label)
            for i in range(n)]


def _rencana(items, rasio=(0.8, 0.1, 0.1)):
    return split.rencanakan(items, rasio, pakai_dhash=False)


def test_kelas_langka_tetap_sampai_ke_valid_dan_test():
    """Kelas yang sesinya cukup wajib muncul di ketiganya.

    `langka` hanya 9 objek di 3 sesi, melawan `umum` yang 1.200 objek di 60
    sesi. Dorongan lunak selalu kalah di perbandingan sebesar ini.
    """
    items = []
    for i in range(60):
        items += _sesi(i, 20, "umum")
    for i in range(60, 63):
        items += _sesi(i, 3, "langka")
    r = _rencana(items)
    for s in ("train", "valid", "test"):
        assert r["kelas"][s].get("langka", 0) > 0, (s, r["kelas"][s])
        assert r["kelas"][s].get("umum", 0) > 0, (s, r["kelas"][s])
    assert not r["kelas_kurang"], r["kelas_kurang"]


def test_kelas_satu_sesi_dilaporkan_apa_adanya():
    """Mustahil ditutup, jadi yang wajib: dikatakan, berikut jumlah sesinya."""
    items = []
    for i in range(40):
        items += _sesi(i, 20, "umum")
    items += _sesi(99, 12, "sekali")          # hanya SATU sesi
    r = _rencana(items)
    assert r["sesi_per_kelas"]["sekali"] == 1, r["sesi_per_kelas"]
    kurang = {s for s, v in r["kelas_kurang"].items() if "sekali" in v}
    assert len(kurang) == 2, r["kelas_kurang"]      # ada di satu split saja
    pesan = " | ".join(r["peringatan"])
    assert "sekali (1 sesi)" in pesan, r["peringatan"]
    assert "3 sesi berbeda" in pesan, r["peringatan"]


def test_menutup_lubang_tidak_boleh_menggali_lubang_lain():
    """Grup yang dipindah tidak boleh mengosongkan kelas dari split asalnya."""
    items = []
    for i in range(30):
        items += _sesi(i, 20, "a")
    for i in range(30, 36):
        items += _sesi(i, 6, "b")
    for i in range(36, 42):
        items += _sesi(i, 6, "c")
    r = _rencana(items)
    for s in ("train", "valid", "test"):
        for k in ("a", "b", "c"):
            assert r["kelas"][s].get(k, 0) > 0, (s, k, r["kelas"][s])


def test_rasio_tidak_dikorbankan_habis_habisan():
    """Cakupan kelas lebih penting daripada rasio, tapi bukan segalanya."""
    items = []
    for i in range(80):
        items += _sesi(i, 25, "umum")
    for i in range(80, 86):
        items += _sesi(i, 4, "langka")
    r = _rencana(items)
    assert r["persen"]["train"] > 60.0, r["persen"]
    for s in ("valid", "test"):
        assert r["persen"][s] > 2.0, r["persen"]


def test_dua_split_saja_tidak_menuntut_tiga_sesi():
    """Rasio test 0 berarti kelas cukup punya dua sesi."""
    items = []
    for i in range(40):
        items += _sesi(i, 20, "umum")
    items += _sesi(90, 6, "dua")
    items += _sesi(91, 6, "dua")
    r = _rencana(items, (0.9, 0.1, 0.0))
    assert r["kelas"]["train"].get("dua", 0) > 0
    assert r["kelas"]["valid"].get("dua", 0) > 0
    assert "dua" not in r["kelas_kurang"].get("valid", [])
    pesan = " | ".join(r["peringatan"])
    assert "3 split" not in pesan, r["peringatan"]


def test_banyak_kelas_langka_tetap_berhenti():
    """Penjaga: perbaikannya diulang, dan ulangannya harus punya batas."""
    items = []
    for i in range(50):
        items += _sesi(i, 10, "umum")
    for k in range(25):                       # 25 kelas langka, 3 sesi masing-masing
        for i in range(3):
            items += _sesi(200 + k * 3 + i, 3, f"langka{k}")
    r = _rencana(items)                        # tidak boleh menggantung
    sampai = sum(1 for k in r["sesi_per_kelas"]
                 if k.startswith("langka")
                 and all(r["kelas"][s].get(k, 0) > 0
                         for s in ("train", "valid", "test")))
    assert sampai >= 20, (sampai, r["kelas_kurang"])
