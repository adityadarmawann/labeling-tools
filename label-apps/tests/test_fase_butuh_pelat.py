"""
Fase yang menempel objek ke pelat tidak boleh jalan tanpa pelat.

LATAR BELAKANG, DIUKUR

Sakelar "Pakai foto latar ruang detektor" dimatikan untuk projek coca-cola,
lalu versinya dibangun: v2, 265.401 gambar. Peringatan tertulis di layar tidak
mencegah apa pun. Diukur dari keluarannya, porsi gambar yang satu warnanya
menutup 40% piksel atau lebih:

    crop_zoom     57,5%  dari   4.586 gambar
    balans_skala  70,5%  dari  70.073 gambar
    balans_kelas  11,5%  dari  60.640 gambar
    asli           1,0%  ·  aug 8,0%  ·  negatif 5,5%

Jadi sekitar 52.000 dari 265.401 gambar, seperlima dataset, berisi objek kecil
di tengah bidang satu warna. Latar polos sebanyak itu adalah pintasan yang
gampang dihafal, dan persis sebab sirsak-v13 melaporkan mAP 0,95 lalu gagal
0/7 di ruang detektor sungguhan.

Dua fase itu memang bekerja dengan menempel ke pelat, jadi tanpa pelat mereka
tidak punya pekerjaan yang masuk akal. Sekarang dilewati di server dan dikunci
di layar.
"""
import time
from pathlib import Path

from app.services import buatversi


def _resep(latar, **fase):
    f = {"crop_zoom": {"aktif": True}, "balans_skala": {"aktif": True},
         "balans_kelas": {"aktif": True}, "porsi_negatif": {"aktif": True}}
    for k, v in fase.items():
        f[k] = {"aktif": v}
    r = {"fase": f, "volume": {"per_gambar": 2}}
    if latar is not None:
        r["latar"] = latar
        r["latar_bawaan"] = latar
    return r


def _bangun(klien, d, resep):
    buatversi.bersihkan_maju("paul")
    from tests.test_versi_buat import _mulai
    r = _mulai(klien, resep=resep)
    assert r["ok"], r
    for _ in range(1800):
        k = buatversi.kemajuan("paul")
        if k.get("selesai") or k.get("galat"):
            break
        time.sleep(0.1)
    assert buatversi.kemajuan("paul").get("selesai"), buatversi.kemajuan("paul")
    import json
    dv = buatversi.dir_versi(d, r["nomor"])
    m = json.loads((dv / "MANIFES.json").read_text())
    asal = {}
    for x in m["berkas"]:
        asal[x["asal"]] = asal.get(x["asal"], 0) + 1
    return r["nomor"], asal


def test_latar_mati_melewati_fase_yang_butuh_pelat(klien, lingkungan):
    from tests.test_versi_buat import PW_PAUL, _ds, masuk
    masuk(klien, "paul", PW_PAUL)
    d = _ds(klien, n_botol=14, n_kaleng=8, n_negatif=4)
    klien.post(f"/setsrc?path={d}")

    # Latar NYALA: kedua fase menghasilkan berkas, jadi ujinya tidak hampa.
    _n1, nyala = _bangun(klien, d, _resep(True))
    assert nyala.get("crop_zoom", 0) > 0, nyala
    assert nyala.get("skala", 0) > 0, nyala

    # Latar MATI: keduanya tidak menghasilkan apa pun, sementara fase yang
    # tidak butuh pelat tetap jalan.
    _n2, mati = _bangun(klien, d, _resep(False))
    assert mati.get("crop_zoom", 0) == 0, mati
    assert mati.get("skala", 0) == 0, mati
    assert mati.get("asli", 0) > 0 and mati.get("aug", 0) > 0, mati


def test_resep_tanpa_kunci_latar_tak_berubah(klien, lingkungan):
    """Resep lama (tanpa "latar") harus berperilaku persis seperti dulu.

    Versi yang sudah pernah dibuat tidak boleh berubah artinya hanya karena
    sakelarnya ditambahkan.
    """
    from tests.test_versi_buat import PW_PAUL, _ds, masuk
    masuk(klien, "paul", PW_PAUL)
    d = _ds(klien, n_botol=14, n_kaleng=8, n_negatif=4)
    klien.post(f"/setsrc?path={d}")
    _n, asal = _bangun(klien, d, _resep(None))
    assert asal.get("crop_zoom", 0) > 0, asal
    assert asal.get("skala", 0) > 0, asal


def test_fase_terkunci_di_layar_saat_latar_mati():
    js = Path("app/static/versi.js").read_text(encoding="utf-8")
    blok = js.split("function catatanLatar()")[1].split("\n  // pernah terlihat.")[0]
    # Dimatikan DAN dikunci, bukan cuma diberi peringatan.
    assert "cb.checked = false" in blok
    assert "cb.disabled = true" in blok
    # Dan dipulihkan ke pilihan orang saat latarnya dinyalakan lagi.
    assert "faseSimpan[id]" in blok
    assert "cb.disabled = false" in blok
    # Alasannya disebut, bukan cuma dikunci diam-diam.
    assert "bidang satu warna" in blok


def test_gerbang_server_tak_bisa_ditembus_resep_langsung(tmp_path):
    """Kuncinya di layar bukan satu-satunya penjaga.

    Resep dikirim klien apa adanya, jadi permintaan langsung bisa menyalakan
    kedua fase itu sambil mematikan latarnya.
    """
    ds = tmp_path / "projek"
    (ds / ".versi").mkdir(parents=True)
    job = buatversi.Pekerjaan(ds, 1, [], {},
                              _resep(False), {}, kunci="uji")
    assert job.latar_mati is True
    assert job.pelat == []
    assert job.fase_crop() == 0
    assert job.fase_skala() == 0

    job2 = buatversi.Pekerjaan(ds, 2, [], {}, _resep(None), {}, kunci="uji")
    assert job2.latar_mati is False
