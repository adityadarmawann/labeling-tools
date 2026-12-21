"""
Training yang tak akan muat ditolak DI MUKA, bukan mati OOM di tengah jalan.

MASALAHNYA. `sam_boleh_gpu` sudah lama melindungi training dari klik SAM:
kalau VRAM menipis, permintaan SAM ditolak dan trainingnya didahulukan.
Kebalikannya tidak ada sama sekali. `vram_bebas_mib()` cuma punya satu
pemanggil, yaitu sam_boleh_gpu itu sendiri, jadi peluncur training tidak
pernah memeriksa VRAM. Akibatnya training yang terlalu besar menyala,
berjalan beberapa menit, lalu mati OOM. Yang dilihat pemakainya hanya
"gagal" tanpa sebab, dan epoch yang sudah berjalan terbuang.

Terukur di RTX 3060 Ti 8 GB, 21 Desember 2026, satu proses segar per titik:

    batch 1 @ 640px  1.948 MiB        batch 1 @ 800px  2.390 MiB
    batch 2 @ 640px  3.236 MiB        batch 2 @ 800px  4.498 MiB

Batch 4 @ 800px diperkirakan ~8,7 GB, yaitu LEBIH BESAR daripada seluruh
kartunya. Jadi ia tak pernah muat, SAM residen atau tidak.
"""
from __future__ import annotations

import pytest

from app.services import gpu_sinyal as G


# ------------------------------------------------------------------
# Perkiraannya harus cocok dengan yang TERUKUR
# ------------------------------------------------------------------

@pytest.mark.parametrize("batch,res,terukur", [
    (1, 640, 1948), (1, 800, 2390), (2, 640, 3236), (2, 800, 4498)])
def test_perkiraan_tak_pernah_di_bawah_yang_terukur(batch, res, terukur):
    """Penjaga yang meremehkan kebutuhan tidak menjaga apa pun. Melebihkan
    boleh, dan memang arah yang dipilih; meremehkan tidak."""
    duga = G.perkiraan_vram_latih("maskrcnn", batch, res)
    assert duga >= terukur, f"meremehkan: duga {duga} < terukur {terukur}"
    # Tapi jangan melebihkan sampai menolak yang sehat.
    assert duga <= terukur * 1.25, f"melebihkan terlalu jauh: {duga}"


def test_naik_bersama_batch_dan_resolusi():
    d = G.perkiraan_vram_latih
    assert d("maskrcnn", 2, 800) > d("maskrcnn", 1, 800)
    assert d("maskrcnn", 1, 1024) > d("maskrcnn", 1, 800)


def test_arsitektur_yang_belum_terukur_TIDAK_ditebak():
    """YOLO terukur jauh lebih ringan dan belum pernah jadi masalah. Menebak
    kebutuhannya akan menolak training yang sebetulnya sehat, dan itu lebih
    merugikan daripada tidak menjaga."""
    for a in ("yolo", "rfdetr", "", "apa_saja"):
        assert G.perkiraan_vram_latih(a, 32, 640) is None


# ------------------------------------------------------------------
# Keputusannya
# ------------------------------------------------------------------

def test_muat_maka_boleh(monkeypatch):
    monkeypatch.setattr(G, "vram_total_mib", lambda: 7842)
    monkeypatch.setattr(G, "vram_bebas_mib", lambda: 7800)
    boleh, sebab = G.latih_boleh_gpu("maskrcnn", 2, 800)
    assert boleh and sebab == ""


def test_kartu_memang_terlalu_kecil_bilang_menunggu_tak_menolong(monkeypatch):
    """Batch 4 @ 800px tak muat di 8 GB berapa pun lamanya ditunggu. Menyuruh
    orang menunggu dalam keadaan itu justru menyesatkan."""
    monkeypatch.setattr(G, "vram_total_mib", lambda: 7842)
    monkeypatch.setattr(G, "vram_bebas_mib", lambda: 7800)
    boleh, sebab = G.latih_boleh_gpu("maskrcnn", 4, 800)
    assert not boleh
    assert "tidak akan menolong" in sebab.lower(), sebab
    assert "batch" in sebab.lower()


def test_gpu_sedang_dipakai_menyebut_angkanya(monkeypatch):
    """Keadaan nyata 21 Desember: server SAM memegang 2.770 MiB."""
    monkeypatch.setattr(G, "vram_total_mib", lambda: 7842)
    monkeypatch.setattr(G, "vram_bebas_mib", lambda: 7842 - 2949)
    # Batch 2 @ 900px MUAT di kartu kosong (5.763 MiB), jadi penolakannya
    # memang soal "sedang dipakai", bukan soal kartunya terlalu kecil.
    boleh, sebab = G.latih_boleh_gpu("maskrcnn", 2, 900)
    assert not boleh
    assert "4893" in sebab, sebab          # yang bebas, disebut apa adanya
    assert "memakai GPU" in sebab, sebab


def test_penolakan_menyebut_batch_yang_MUAT(monkeypatch):
    """Menolak tanpa memberi jalan keluar membuat orang menebak-nebak."""
    monkeypatch.setattr(G, "vram_total_mib", lambda: 7842)
    monkeypatch.setattr(G, "vram_bebas_mib", lambda: 7842)
    boleh, sebab = G.latih_boleh_gpu("maskrcnn", 8, 800)
    assert not boleh
    muat = G.batch_muat("maskrcnn", 800, 7842)
    assert muat >= 1
    assert f"Batch {muat}" in sebab, (muat, sebab)


def test_batch_muat_sesuai_pengukuran():
    """Di kartu 8 GB yang kosong: batch 3 @ 800px masih muat, batch 4 tidak.

    Batch 4 diperkirakan 8.724 MiB, LEBIH BESAR daripada seluruh kartunya,
    jadi ia tak pernah muat. Batch 3 diperkirakan 6.708 MiB; ekstrapolasi
    dari yang terukur (b1 2.390, b2 4.498, selisih 2.108 per gambar di
    800px) memberi ~6.606 MiB, jadi perkiraannya sedikit melebihkan, arah
    yang memang dipilih untuk sebuah penjaga."""
    assert G.batch_muat("maskrcnn", 800, 7842) == 3
    assert G.perkiraan_vram_latih("maskrcnn", 4, 800) > 7842


def test_tak_terukur_TIDAK_menghalangi(monkeypatch):
    """Sama seperti sam_boleh_gpu. NVML pernah mati sendiri (ketimpangan
    versi driver 18 Desember), dan dalam keadaan itu menolak SEMUA training
    jauh lebih merusak daripada membiarkannya lewat."""
    monkeypatch.setattr(G, "vram_total_mib", lambda: None)
    monkeypatch.setattr(G, "vram_bebas_mib", lambda: None)
    boleh, sebab = G.latih_boleh_gpu("maskrcnn", 8, 1333)
    assert boleh and sebab == ""


def test_yolo_tak_pernah_dihalangi(monkeypatch):
    """Yang sudah berjalan baik jangan ikut terganggu."""
    monkeypatch.setattr(G, "vram_total_mib", lambda: 7842)
    monkeypatch.setattr(G, "vram_bebas_mib", lambda: 100)
    boleh, _ = G.latih_boleh_gpu("yolo", 64, 1280)
    assert boleh


# ------------------------------------------------------------------
# Peluncurnya benar-benar memakainya
# ------------------------------------------------------------------

def test_peluncur_menolak_sebelum_menyalakan_subproses(tmp_path, monkeypatch):
    """Kalau gerbangnya ada tetapi tak dipasang di jalur peluncuran, tak ada
    satu pun uji di atas yang akan gagal, dan trainingnya tetap mati OOM."""
    from app.services import latih

    latih._tulis(tmp_path, 1, {
        "nomor": 1, "versi": 1, "arsitektur": "maskrcnn",
        "maskrcnn_model": "r50v2", "tugas": "segment", "keadaan": "antre",
        "pid": 0, "par": {"batch_size": 8, "resolution": 1024}})
    monkeypatch.setattr(G, "vram_total_mib", lambda: 7842)
    monkeypatch.setattr(G, "vram_bebas_mib", lambda: 7842)

    def jangan_dipanggil(*a, **k):
        raise AssertionError("subproses training terlanjur dinyalakan")

    monkeypatch.setattr(latih.subprocess, "Popen", jangan_dipanggil)
    with pytest.raises(RuntimeError) as e:
        latih.jalankan(tmp_path, 1)
    assert "VRAM" in str(e.value), str(e.value)


def test_peluncur_membiarkan_yang_muat(tmp_path, monkeypatch):
    """Dan jangan sampai gerbangnya menolak yang sehat."""
    from app.services import latih

    latih._tulis(tmp_path, 1, {
        "nomor": 1, "versi": 1, "arsitektur": "maskrcnn",
        "maskrcnn_model": "r50v2", "tugas": "segment", "keadaan": "antre",
        "pid": 0, "par": {"batch_size": 2, "resolution": 800}})
    monkeypatch.setattr(G, "vram_total_mib", lambda: 7842)
    monkeypatch.setattr(G, "vram_bebas_mib", lambda: 7842)

    class FakePopen:
        def __init__(self, *a, **k):
            pass

        def poll(self):
            return None

        @property
        def pid(self):
            return 4242

    monkeypatch.setattr(latih.subprocess, "Popen", FakePopen)
    hasil = latih.jalankan(tmp_path, 1)
    assert hasil.get("pid") == 4242


def test_TIDAK_menolak_yang_sudah_terbukti_berjalan(monkeypatch):
    """Regresi.

    Versi pertama penjaga ini memakai VRAM_SISA_MIB (800 MiB) milik SAM, dan
    akibatnya menolak batch 2 @ 800px pada keadaan GPU yang sama persis di
    mana konfigurasi itu BARU SAJA terbukti berjalan (terukur 4.498 MiB,
    bebas 5.315 MiB). Penjaga yang menolak yang sehat itu merusak, bukan
    menjaga, dan kerusakannya tak kelihatan dari uji mana pun yang hanya
    memeriksa bahwa penolakan terjadi.

    Angka di bawah adalah keadaan nyata 21 Desember 2026, dengan server SAM
    memegang 2.877 MiB.
    """
    monkeypatch.setattr(G, "vram_total_mib", lambda: 8192)
    monkeypatch.setattr(G, "vram_bebas_mib", lambda: 5315)
    boleh, sebab = G.latih_boleh_gpu("maskrcnn", 2, 800)
    assert boleh, f"menolak konfigurasi yang terbukti jalan: {sebab}"


def test_penyangga_latih_lebih_kecil_daripada_penyangga_sam():
    """Keduanya menjawab hal berbeda: 800 MiB milik SAM untuk lonjakan
    sesaat yang puncaknya tak diketahui, penyangga training untuk puncak
    yang justru sudah terukur. Menyamakannya mengembalikan bug di atas."""
    assert G.VRAM_SISA_LATIH_MIB < G.VRAM_SISA_MIB
