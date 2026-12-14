"""SAM tidak boleh diam-diam pindah ke CPU selagi VRAM masih bisa dibebaskan.

Terukur di prod 1 Desember 2026, sejak restart terakhir:

    klik di GPU   23.226   median 0,04 dtk   p95 0,31 dtk
    klik di CPU   12.454   median 0,03 dtk   p95 1,36 dtk   maks 3,34 dtk

Jadi 35% klik berjalan di CPU, dan alasannya di log SELALU satu kalimat yang
sama, 12.454 kali:

    SAM sam2:small ke CPU: VRAM bebas 2,29 GB, butuh 2,60 GB,
    yang menggenggam: sam2:small

Yang diminta sam2:small, dan yang disebut menggenggam juga sam2:small. Itu
mustahil: kalau ia memang sudah di GPU, pintasan di atasnya ("sudah termuat,
tak butuh ruang baru") pasti sudah mengembalikan True. Nama itu datang dari
osam_api.residen(), sebuah catatan modul berisi "model terakhir dipakai" yang
bisa basi. Yang benar-benar memegang VRAM saat itu model LAIN, sam3:latest,
dipakai pelabel kedua.

Akibatnya fatal justru karena kebetulan namanya sama: syarat lama

    if bebas < butuh and lepas_dari not in (None, model)

bernilai SALAH, sehingga pembongkaran dilewati seluruhnya dan jalurnya
langsung ke CPU, tepat pada keadaan yang paling mudah ditolong (ada model lain
yang tinggal dibongkar). Sekali satu klik jatuh ke CPU, modelnya dimuat ke
klien CPU yang terpisah, dan termuat_di_gpu() -- yang hanya melihat klien CUDA
-- tak akan pernah melihatnya lagi. Lingkarannya mengunci diri sendiri.
"""
from __future__ import annotations

import pytest

from app.services import autolabel, gpu_sinyal

# Uji di berkas ini MENAMBAL torch.cuda, jadi yang dibutuhkannya modul torch,
# bukan GPU yang sungguhan. Di .venv pengembangan torch SENGAJA tidak dipasang
# (alasannya ditulis di requirements-gpu.txt: suite yang hijau di sana
# membuktikan aplikasi benar-benar hidup tanpa torch), jadi di situ uji ini
# DILEWATI, bukan digagalkan.
#
# Bedanya bukan kosmetik. Enam baris FAILED yang sebabnya "memang begitu
# rancangannya" melatih orang mengabaikan warna merah, dan suite yang
# merahnya dianggap wajar berhenti jadi alat ukur. Yang menjaga jalur ini
# tetap .venv-gpu, tempat uji ini benar-benar berjalan.
torch = pytest.importorskip(
    "torch",
    reason="jalur VRAM SAM menambal torch.cuda; jalankan di .venv-gpu")


@pytest.fixture
def gpu(monkeypatch):
    """Mesin pura-pura: mode GPU, tak ada training, osam versi baru."""
    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu", raising=False)
    monkeypatch.setattr(autolabel, "OSAM_GPU", False, raising=False)
    monkeypatch.setattr(gpu_sinyal, "latih_aktif", lambda: False)
    monkeypatch.setattr(autolabel.osam_api, "baru", lambda: True)
    return monkeypatch


def _vram(monkeypatch, urutan):
    """torch.cuda.mem_get_info palsu yang menjawab berurutan tiap dipanggil."""
    sisa = list(urutan)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(
        torch.cuda, "mem_get_info",
        lambda *a, **k: (sisa.pop(0) if len(sisa) > 1 else sisa[0], 8_000_000_000))
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: None)


def test_sudah_di_gpu_tak_butuh_ruang_baru(gpu, monkeypatch):
    _vram(monkeypatch, [1_000_000_000])          # nyaris penuh
    monkeypatch.setattr(autolabel.osam_api, "termuat_di_gpu",
                        lambda: {"sam2:small"})
    dibongkar = []
    monkeypatch.setattr(autolabel.osam_api, "lepas_selain",
                        lambda m, gpu=True: dibongkar.append(m) or [])
    assert autolabel._boleh_gpu_osam("sam2:small") is True
    assert dibongkar == [], "yang sudah di GPU tak boleh memicu pembongkaran"


def test_model_lain_dibongkar_walau_catatan_residen_basi(gpu, monkeypatch):
    """Inti perbaikannya, persis keadaan prod yang terukur.

    residen() basi menyebut nama yang SAMA dengan yang diminta, sedangkan yang
    benar-benar di GPU model lain. Dulu ini lolos ke CPU tanpa mencoba apa pun.
    """
    # 2,29 GB bebas (kurang dari 2,60 yang dibutuhkan), lalu 4,10 GB sesudah
    # model lain dibongkar.
    _vram(monkeypatch, [2_290_000_000, 4_100_000_000])
    monkeypatch.setattr(autolabel.osam_api, "termuat_di_gpu",
                        lambda: {"sam3:latest"})
    monkeypatch.setattr(autolabel.osam_api, "residen", lambda: "sam2:small")
    dibongkar = []

    def _lepas(m, gpu=True):
        dibongkar.append(m)
        return ["sam3:latest"]

    monkeypatch.setattr(autolabel.osam_api, "lepas_selain", _lepas)
    monkeypatch.setattr(autolabel.osam_api, "tutup",
                        lambda: pytest.fail("tak perlu menutup server"))

    assert autolabel._boleh_gpu_osam("sam2:small") is True
    assert dibongkar == ["sam2:small"], "model LAIN harus dibongkar lebih dulu"


def test_server_ditutup_kalau_membongkar_tak_cukup(gpu, monkeypatch):
    _vram(monkeypatch, [1_000_000_000, 1_050_000_000, 8_000_000_000])
    monkeypatch.setattr(autolabel.osam_api, "termuat_di_gpu", lambda: set())
    monkeypatch.setattr(autolabel.osam_api, "lepas_selain",
                        lambda m, gpu=True: [])
    ditutup = []
    monkeypatch.setattr(autolabel.osam_api, "tutup",
                        lambda: ditutup.append(True))
    assert autolabel._boleh_gpu_osam("sam2:small") is True
    assert ditutup == [True]


def test_keadaan_gpu_ditanyakan_sekali(gpu, monkeypatch):
    """Tiap panggilan termuat_di_gpu() satu perjalanan ke proses server."""
    n = []
    monkeypatch.setattr(autolabel.osam_api, "termuat_di_gpu",
                        lambda: n.append(1) or {"sam2:small"})
    _vram(monkeypatch, [5_000_000_000])
    autolabel._boleh_gpu_osam("sam2:small")
    assert len(n) == 1


# ------------------------------------------------- saklar paksa LABELAPP_OSAM_GPU

def test_paksa_tetap_membebaskan_ruang_lebih_dulu(gpu, monkeypatch):
    """"Paksa" tidak boleh berarti "lewati persiapannya".

    Dulu saklar ini `return True` seketika, sehingga pembongkaran model lain
    ikut terlewat: ia menaikkan SAM ke GPU tanpa menyiapkan ruangnya, lalu
    pembuatan sesi gagal dan osam sendiri membuangnya ke CPU. Saklar yang
    tidak benar-benar memaksa apa pun.
    """
    monkeypatch.setattr(autolabel, "OSAM_GPU", True, raising=False)
    _vram(monkeypatch, [1_000_000_000, 4_000_000_000])
    monkeypatch.setattr(autolabel.osam_api, "termuat_di_gpu",
                        lambda: {"sam3:latest"})
    dibongkar = []
    monkeypatch.setattr(autolabel.osam_api, "lepas_selain",
                        lambda m, gpu=True: dibongkar.append(m) or ["sam3:latest"])
    assert autolabel._boleh_gpu_osam("sam2:small") is True
    assert dibongkar == ["sam2:small"], "ruangnya tetap harus disiapkan"


def test_paksa_tak_pernah_jatuh_ke_cpu(gpu, monkeypatch):
    """Sesudah semua usaha, ruangnya tetap kurang: tanpa saklar ke CPU,
    dengan saklar tetap GPU."""
    monkeypatch.setattr(autolabel.osam_api, "termuat_di_gpu", lambda: set())
    monkeypatch.setattr(autolabel.osam_api, "lepas_selain",
                        lambda m, gpu=True: [])
    monkeypatch.setattr(autolabel.osam_api, "tutup", lambda: None)

    monkeypatch.setattr(autolabel, "OSAM_GPU", False, raising=False)
    _vram(monkeypatch, [500_000_000])
    assert autolabel._boleh_gpu_osam("sam2:small") is False

    monkeypatch.setattr(autolabel, "OSAM_GPU", True, raising=False)
    _vram(monkeypatch, [500_000_000])
    assert autolabel._boleh_gpu_osam("sam2:small") is True


def test_training_tetap_menang_atas_saklar_paksa(monkeypatch, tmp_path):
    """Merebut VRAM dari training yang sudah berjam-jam lebih mahal daripada
    klik yang lambat. Saklar paksa TIDAK boleh melewati penjaga ini.

    Maksudnya tetap, caranya berubah. Dulu penjaga ini mewujudkan diri dengan
    menurunkan SAM ke CPU. Itu keliru: terukur 14 Desember 2026, SAM 3 dan
    training muat bersama di GPU 8 GB (total ~4,6 dari 8,2 GB), sedangkan
    SAM di CPU memakan lebih dari 150% CPU dan ikut menjatuhkan mesin lewat
    `global_oom`. Sekarang penjaganya menolak permintaan SAM, bukan
    memindahkannya ke CPU.
    """
    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu", raising=False)
    monkeypatch.setattr(autolabel, "OSAM_GPU", True, raising=False)
    monkeypatch.setattr(gpu_sinyal, "latih_aktif", lambda: True)
    monkeypatch.setattr(gpu_sinyal, "vram_bebas_mib", lambda: 400)
    with pytest.raises(autolabel.GpuPenuh):
        autolabel._boleh_gpu_osam("sam2:small")


def test_sam_dan_training_berdampingan_saat_vram_cukup(monkeypatch):
    """Dan inilah keadaan yang SEHARUSNYA biasa terjadi: keduanya jalan."""
    import sys
    kelas = type("T", (), {})
    t = kelas(); t.cuda = kelas()
    t.cuda.is_available = staticmethod(lambda: True)
    t.cuda.mem_get_info = staticmethod(lambda: (4_200_000_000, 8_200_000_000))
    monkeypatch.setitem(sys.modules, "torch", t)
    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu", raising=False)
    monkeypatch.setattr(autolabel, "OSAM_GPU", True, raising=False)
    monkeypatch.setattr(gpu_sinyal, "latih_aktif", lambda: True)
    monkeypatch.setattr(gpu_sinyal, "vram_bebas_mib", lambda: 4026)
    assert autolabel._boleh_gpu_osam("sam2:small") is True


def test_prod_menyalakan_saklarnya():
    import pathlib
    env = (pathlib.Path(__file__).resolve().parents[1] / "env" / "prod.env").read_text()
    assert "LABELAPP_OSAM_GPU=1" in env
