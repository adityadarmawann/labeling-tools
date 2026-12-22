"""
Pembebasan VRAM SAM saat training + penanda GPU antar-proses (gpu_sinyal).

Tujuannya: di GPU 8 GB, sesi SAM (sam2:small ~4 GB) yang residen di proses app
tidak boleh membuat training OOM. Dua mekanisme diuji di sini:
  1. gpu_sinyal: penanda "training memegang GPU", tahan terhadap penanda basi.
  2. autolabel.bebaskan_gpu() melepas sesi SAM; _boleh_gpu_osam & MobileSAM
     memilih CPU selama training aktif.
"""
from __future__ import annotations

import os
import pathlib

import pytest

from app.services import gpu_sinyal, autolabel


@pytest.fixture(autouse=True)
def _penanda_terisolasi(tmp_path, monkeypatch):
    """Penanda GPU ada di /tmp dan dibagi seluruh mesin. Saat suite berjalan
    paralel (atau ada training nyata), itu bisa saling mengganggu. Arahkan ke
    berkas sementara per-test supaya test ini tak pernah menyentuh penanda asli."""
    monkeypatch.setattr(gpu_sinyal, "_MARKER", tmp_path / "gpu-aktif.json")


def _bersihkan():
    gpu_sinyal.lepas_latih()


def test_penanda_roundtrip_dan_basi():
    _bersihkan()
    assert gpu_sinyal.latih_aktif() is False
    gpu_sinyal.tandai_latih(os.getpid())        # proses hidup
    assert gpu_sinyal.latih_aktif() is True
    gpu_sinyal.lepas_latih()
    assert gpu_sinyal.latih_aktif() is False
    # PID yang pasti sudah mati -> penanda dianggap basi, dibersihkan.
    gpu_sinyal.tandai_latih(2 ** 30)
    assert gpu_sinyal.latih_aktif() is False
    _bersihkan()


def test_penanda_pid_init_dianggap_basi():
    # Marker ber-pid 1 (init) pernah terjadi: training menulisnya lalu mati di
    # reboot. init SELALU hidup, jadi tanpa penjagaan latih_aktif macet True
    # selamanya (SAM dipaksa CPU, auto-label terblokir). pid <= 1 harus basi.
    import json
    _bersihkan()
    gpu_sinyal._MARKER.write_text(json.dumps({"pid": 1}))
    assert gpu_sinyal.latih_aktif() is False
    assert not gpu_sinyal._MARKER.exists()          # basi -> ikut dibersihkan
    gpu_sinyal._MARKER.write_text(json.dumps({"pid": 0}))
    assert gpu_sinyal.latih_aktif() is False
    _bersihkan()


def test_tandai_latih_tak_pernah_tulis_pid_init(monkeypatch):
    """pid 1 (init) tak pernah training, dan kini penandanya TIDAK ditulis
    sama sekali.

    Dulu ia tetap ditulis memakai pid proses sendiri. Niatnya baik, akibatnya
    tidak: di jalur peluncuran training, pid sendiri adalah proses APLIKASI,
    jadi penandanya bertahan selama aplikasi hidup dan seluruh mesin mengira
    ada training yang tak pernah selesai.
    """
    _bersihkan()
    gpu_sinyal.tandai_latih(1)
    assert not gpu_sinyal._MARKER.exists()
    assert gpu_sinyal.latih_aktif() is False
    _bersihkan()


def test_osam_gpu_eligible_dan_hybrid_sam3():
    # Diukur di stack sekarang: sam2, YOLO-World, DAN SAM 3 semua boleh GPU.
    for m in ("sam2:small", "yoloworld:latest", "sam3:latest"):
        assert m in autolabel.OSAM_GPU_KECIL
    # SAM 3 memuncak ~6,8 GB -> butuh VRAM bebas lebih besar dari default.
    assert autolabel.OSAM_GPU_BEBAS["sam3:latest"] > autolabel.OSAM_GPU_MIN_BEBAS

    class _B:
        def __init__(self, u):
            self.url = u
    # Hybrid SAM 3: hanya image_encoder di GPU; language_encoder + decoder CPU.
    assert autolabel._blob_boleh_gpu("sam3:latest",
                                     _B("https://x/sam3_image_encoder.onnx")) is True
    assert autolabel._blob_boleh_gpu("sam3:latest",
                                     _B("https://x/sam3_language_encoder.onnx")) is False
    assert autolabel._blob_boleh_gpu("sam3:latest",
                                     _B("https://x/sam3_decoder.onnx")) is False
    # Model non-SAM3: semua sesinya boleh GPU.
    assert autolabel._blob_boleh_gpu("yoloworld:latest",
                                     _B("https://x/yoloworld.onnx")) is True


def test_bebaskan_gpu_melepas_sesi_mobilesam():
    _bersihkan()
    # Pura-pura ada sesi MobileSAM residen; bebaskan harus melepasnya.
    autolabel._sesi_mobilesam = object()
    assert autolabel.bebaskan_gpu() is True
    assert autolabel._sesi_mobilesam is None
    # Tak ada yang residen -> aman, tak ada efek.
    assert autolabel.bebaskan_gpu() is False


def test_sam_tetap_di_gpu_saat_training_aktif_dan_vram_cukup(monkeypatch):
    """KEBIJAKANNYA BERUBAH, DAN INI UJI YANG DULU MENJAGA YANG LAMA.

    Dulu di sini ditegaskan: training aktif -> SAM ke CPU, apa pun sisa
    VRAM-nya. Anggapan di baliknya (VRAM 8 GB tak muat untuk keduanya) tidak
    pernah diukur. Diukur 14 Desember 2026 di RTX 3060 Ti 8 GB dengan sesi
    SAM 3 tetap penuh (3.798 MiB): training detect batch 32 memuncak 3.422
    MiB dan segment batch 32 memuncak 3.410 MiB, total ~4,6 dari 8,2 GB.
    Keduanya muat dengan sisa ~3,5 GB.

    Dan penurunan ke CPU itu sendiri yang merusak: inferensi SAM di CPU
    memakan lebih dari 150% CPU dan beberapa GB RAM di atas beban training.
    Jam 09:32:31 hari itu kernel mencatat `global_oom`, membunuh proses
    ber-RSS 10,6 GB, dan seluruh server tidak bisa diakses.
    """
    _bersihkan()
    # torch ditiru: venv CPU memang tidak memasangnya, dan yang diuji di sini
    # keputusan berdampingannya, bukan ketersediaan paket.
    import sys
    kelas = type("T", (), {})
    t = kelas(); t.cuda = kelas()
    t.cuda.is_available = staticmethod(lambda: True)
    t.cuda.mem_get_info = staticmethod(lambda: (4_200_000_000, 8_200_000_000))
    monkeypatch.setitem(sys.modules, "torch", t)
    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu", raising=False)
    monkeypatch.setattr(autolabel.gpu_sinyal, "vram_bebas_mib", lambda: 4026)
    gpu_sinyal.tandai_latih(os.getpid())
    try:
        assert autolabel._boleh_gpu_osam("sam2:small") is True
    finally:
        _bersihkan()


def test_sam_ditolak_bukan_diturunkan_saat_vram_sesak(monkeypatch):
    """Maksud lama tetap dijaga: jangan merebut VRAM dari training yang sudah
    berjalan berjam-jam. Yang berubah cuma CARANYA. Dulu SAM diturunkan ke
    CPU; sekarang permintaannya DITOLAK, sebab CPU justru menyeret mesinnya."""
    _bersihkan()
    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu", raising=False)
    monkeypatch.setattr(autolabel.gpu_sinyal, "vram_bebas_mib", lambda: 400)
    gpu_sinyal.tandai_latih(os.getpid())
    try:
        with pytest.raises(autolabel.GpuPenuh) as e:
            autolabel._boleh_gpu_osam("sam2:small")
        assert "cpu" not in str(e.value).lower(), "jangan pernah menyarankan CPU"
    finally:
        _bersihkan()


def test_ambang_vram_sam3_ikut_versi_osam(monkeypatch):
    """Ambang 7,2 GB itu milik bobot float32 di osam 0.5, bukan hukum alam.

    Diukur di mesin ini, proses segar, satu model saja, di luar yang sudah
    dipakai proses lain: sam2:small ~2,2 GB dan sam3:latest ~2,8 GB dengan
    bobot float16 di osam 0.12. Membawa ambang lama ke sana membuat SAM 3
    praktis selalu jatuh ke CPU, dan di CPU ia terukur 67 detik per klik
    lewat jalur aplikasi.
    """
    from app.services import autolabel

    assert autolabel.OSAM_GPU_BEBAS["sam3:latest"] > autolabel.OSAM_GPU_MIN_BEBAS
    # Di osam 0.12 ambangnya PER MODEL, diukur, dan jauh lebih rendah.
    baru_ = autolabel.OSAM_GPU_BEBAS_OSAM_BARU["sam3:latest"]
    assert baru_ < autolabel.OSAM_GPU_BEBAS["sam3:latest"] / 2
    # Model kecil tak boleh ikut menanggung ambang milik model besar: satu
    # angka rata selalu ditentukan yang terbesar, dan itu yang membuat
    # sam2:small dikirim ke CPU saat VRAM bebas 3,35 GB padahal ia cuma
    # butuh 2,2 GB.
    assert autolabel.OSAM_GPU_MIN_BEBAS_BARU < baru_
    for kecil in ("sam2:small", "sam2:tiny", "efficientsam:10m"):
        butuh = autolabel.OSAM_GPU_BEBAS_OSAM_BARU.get(
            kecil, autolabel.OSAM_GPU_MIN_BEBAS_BARU)
        assert butuh <= autolabel.OSAM_GPU_MIN_BEBAS_BARU, kecil
    assert (autolabel.OSAM_GPU_BEBAS_OSAM_BARU["sam2:large"]
            > autolabel.OSAM_GPU_BEBAS_OSAM_BARU["sam3:latest"]), \
        "sam2:large yang paling lapar (3,2 GB), ambangnya harus paling tinggi"

    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu")
    monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: False)

    kelas = type("T", (), {})
    torch_palsu = kelas()
    torch_palsu.cuda = kelas()
    torch_palsu.cuda.is_available = staticmethod(lambda: True)
    # 6,0 GB bebas: cukup untuk ambang umum 4,7 GB, tak cukup untuk 7,2 GB.
    torch_palsu.cuda.mem_get_info = staticmethod(lambda: (6_000_000_000,
                                                          8_200_000_000))
    import sys
    monkeypatch.setitem(sys.modules, "torch", torch_palsu)

    monkeypatch.setattr(autolabel.osam_api, "baru", lambda: False)
    assert autolabel._boleh_gpu_osam("sam3:latest") is False

    monkeypatch.setattr(autolabel.osam_api, "baru", lambda: True)
    assert autolabel._boleh_gpu_osam("sam3:latest") is True, \
        "dengan float16 ia harus boleh naik GPU pada sisa VRAM yang sama"
    assert autolabel._boleh_gpu_osam("sam2:small") is True


def test_ambang_baru_tak_menjatuhkan_sam_ke_cpu(monkeypatch):
    """Sisa VRAM 4,5 GB adalah keadaan NYATA di prod, bukan karangan.

    Proses prod sendiri memegang ~3,3 GB untuk konteks CUDA torch, jadi yang
    tersisa 4,5 GB. Dengan ambang lama 4,7 GB, SAM tak pernah sekali pun naik
    GPU di sana: log prod mencatat "Initialized inference sessions on 'cpu'"
    untuk SAM 3 maupun sam2:small, dan satu gambar makan 19 detik.
    """
    import sys

    from app.services import autolabel

    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu")
    monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: False)
    # VRAM bebas dipalsukan: uji ini soal LOGIKA perutean, bukan soal
    # kartu yang sedang dipakai. Tanpa baris ini ia ditolak gerbang
    # VRAM sungguhan begitu ada training berjalan, dan gerbang
    # deploy jadi tersandera beban yang tak ada hubungannya.
    # Dipasang PER UJI, bukan global: uji yang benar-benar
    # melakukan inferensi harus tetap melihat kartu apa adanya.
    monkeypatch.setattr(autolabel.gpu_sinyal, "vram_bebas_mib", lambda: 6000)
    monkeypatch.setattr(autolabel, "OSAM_GPU", False)
    kelas = type("T", (), {})
    t = kelas(); t.cuda = kelas()
    t.cuda.is_available = staticmethod(lambda: True)
    t.cuda.mem_get_info = staticmethod(lambda: (4_500_000_000, 8_200_000_000))
    monkeypatch.setitem(sys.modules, "torch", t)

    monkeypatch.setattr(autolabel.osam_api, "baru", lambda: True)
    for m in ("sam2:small", "sam2:latest", "sam2:large", "sam3:latest"):
        assert autolabel._boleh_gpu_osam(m) is True, m


def test_semua_model_pilihan_boleh_naik_gpu():
    """Model yang bisa dipilih orang tetapi tak ada di daftar GPU berarti
    memilih CPU tanpa ada yang memberi tahu. Itu yang terjadi pada sam2:large
    dan sam2:latest: keduanya ditawarkan sejak kemarin, keduanya selalu di
    CPU, dan yang terasa adalah "kok sama saja lambatnya"."""
    from app.services import autolabel

    lewat_osam = {m for m in autolabel.MODEL_DIIZINKAN if m != "mobilesam"}
    tertinggal = lewat_osam - autolabel.OSAM_GPU_KECIL
    assert not tertinggal, f"tak pernah bisa naik GPU: {sorted(tertinggal)}"


def test_saklar_paksa_benar_benar_memaksa(monkeypatch):
    """ANNOTATE_OSAM_GPU=1 menjanjikan "semua model osam ke GPU".

    Dulu ia hanya melewati penjaga ukuran, sedangkan ambang VRAM tetap
    menjatuhkannya ke CPU: saklar yang tidak benar-benar memaksa. Penjaga
    training tetap berlaku, dan itu disengaja.
    """
    import sys

    from app.services import autolabel

    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu")
    monkeypatch.setattr(autolabel, "OSAM_GPU", True)
    kelas = type("T", (), {})
    t = kelas(); t.cuda = kelas()
    t.cuda.is_available = staticmethod(lambda: True)
    t.cuda.mem_get_info = staticmethod(lambda: (500_000_000, 8_200_000_000))
    monkeypatch.setitem(sys.modules, "torch", t)

    monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: False)
    assert autolabel._boleh_gpu_osam("sam3:latest") is True, \
        "VRAM sesak pun, saklar paksa harus tetap GPU"

    # Saklar paksa tidak boleh MEREBUT VRAM dari training. Dulu itu diwujudkan
    # dengan menurunkan SAM ke CPU; sekarang dengan menolak permintaannya,
    # sebab CPU justru menyeret mesin yang sedang melatih.
    monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: True)
    monkeypatch.setattr(autolabel.gpu_sinyal, "vram_bebas_mib", lambda: 400)
    with pytest.raises(autolabel.GpuPenuh):
        autolabel._boleh_gpu_osam("sam3:latest")


def test_model_lain_dilepas_sebelum_menyerah_ke_cpu(monkeypatch):
    """VRAM yang ditahan model LAIN bukan alasan sah untuk pindah ke CPU.

    Memuat ulang dibayar sekali beberapa detik; CPU dibayar puluhan detik
    setiap gambar (terukur: sam3:latest 28 dtk per gambar di CPU, 1,3 dtk di
    GPU).
    """
    import sys

    from app.services import autolabel

    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu")
    monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: False)
    # VRAM bebas dipalsukan: uji ini soal LOGIKA perutean, bukan soal
    # kartu yang sedang dipakai. Tanpa baris ini ia ditolak gerbang
    # VRAM sungguhan begitu ada training berjalan, dan gerbang
    # deploy jadi tersandera beban yang tak ada hubungannya.
    # Dipasang PER UJI, bukan global: uji yang benar-benar
    # melakukan inferensi harus tetap melihat kartu apa adanya.
    monkeypatch.setattr(autolabel.gpu_sinyal, "vram_bebas_mib", lambda: 6000)
    monkeypatch.setattr(autolabel, "OSAM_GPU", False)
    monkeypatch.setattr(autolabel.osam_api, "baru", lambda: True)

    keadaan = {"bebas": 1_000_000_000, "dilepas": False}

    def tutup():
        keadaan["dilepas"] = True
        keadaan["bebas"] = 6_000_000_000     # model lain melepaskan VRAM-nya
        return True

    monkeypatch.setattr(autolabel.osam_api, "tutup", tutup)
    monkeypatch.setattr(autolabel.osam_api, "residen", lambda: "sam2:large")

    kelas = type("T", (), {})
    t = kelas(); t.cuda = kelas()
    t.cuda.is_available = staticmethod(lambda: True)
    t.cuda.empty_cache = staticmethod(lambda: None)
    t.cuda.mem_get_info = staticmethod(
        lambda: (keadaan["bebas"], 8_200_000_000))
    monkeypatch.setitem(sys.modules, "torch", t)

    assert autolabel._boleh_gpu_osam("sam3:latest") is True
    assert keadaan["dilepas"] is True


def test_model_yang_sama_tak_dilepas_percuma(monkeypatch):
    """Kalau yang di GPU justru model yang diminta, melepasnya hanya membuat
    ia dimuat ulang tanpa alasan -- dan ia memang tak butuh ruang baru.

    "Yang di GPU" ditanyakan ke osam lewat termuat_di_gpu(), BUKAN ke catatan
    residen() di modul ini. Uji ini dulu memakai residen(), dan dengan begitu
    ia justru mengunci bug yang terukur di prod 1 Desember 2026: catatan itu
    basi, menyebut nama yang kebetulan sama dengan yang diminta, sehingga
    pembongkaran dilewati dan 12.454 klik jatuh ke CPU. Lihat
    test_gerbang_gpu_sam.py.
    """
    import sys

    from app.services import autolabel

    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu")
    monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: False)
    # VRAM bebas dipalsukan: uji ini soal LOGIKA perutean, bukan soal
    # kartu yang sedang dipakai. Tanpa baris ini ia ditolak gerbang
    # VRAM sungguhan begitu ada training berjalan, dan gerbang
    # deploy jadi tersandera beban yang tak ada hubungannya.
    # Dipasang PER UJI, bukan global: uji yang benar-benar
    # melakukan inferensi harus tetap melihat kartu apa adanya.
    monkeypatch.setattr(autolabel.gpu_sinyal, "vram_bebas_mib", lambda: 6000)
    monkeypatch.setattr(autolabel, "OSAM_GPU", False)
    monkeypatch.setattr(autolabel.osam_api, "baru", lambda: True)
    monkeypatch.setattr(autolabel.osam_api, "termuat_di_gpu",
                        lambda: {"sam3:latest"})

    dilepas = []
    monkeypatch.setattr(autolabel.osam_api, "tutup",
                        lambda: dilepas.append(True))
    monkeypatch.setattr(autolabel.osam_api, "lepas_selain",
                        lambda m, gpu=True: dilepas.append(m) or [])
    kelas = type("T", (), {})
    t = kelas(); t.cuda = kelas()
    t.cuda.is_available = staticmethod(lambda: True)
    t.cuda.mem_get_info = staticmethod(lambda: (1_000_000_000, 8_200_000_000))
    monkeypatch.setitem(sys.modules, "torch", t)

    # Sudah di GPU: dipakai di sana, dan tak ada yang dilepas.
    assert autolabel._boleh_gpu_osam("sam3:latest") is True
    assert dilepas == [], "jangan melepas model yang justru sedang diminta"


def test_tiap_jalan_ke_cpu_menyebut_alasannya(monkeypatch, caplog):
    """Jalan menuju CPU yang DIAM membuat "kok SAM lambat" tak bisa dijawab.

    Terbukti di prod: ada model dimuat di 'cpu' tanpa satu pun baris yang
    menyebut sebabnya, sementara satu-satunya jalur yang mencatat hanyalah
    ambang VRAM. Empat jalur lain diam, dan menebak di antara empat
    kemungkinan bukan diagnosis.
    """
    import logging
    import sys

    from app.services import autolabel

    kelas = type("T", (), {})
    t = kelas(); t.cuda = kelas()
    t.cuda.is_available = staticmethod(lambda: True)
    t.cuda.mem_get_info = staticmethod(lambda: (8_000_000_000, 8_200_000_000))
    monkeypatch.setitem(sys.modules, "torch", t)
    monkeypatch.setattr(autolabel, "OSAM_GPU", False)
    monkeypatch.setattr(autolabel.osam_api, "baru", lambda: True)

    def sebab(siapkan) -> str:
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="labelapp.autolabel"):
            siapkan()
            assert autolabel._boleh_gpu_osam("sam2:small") is False
        return " ".join(r.getMessage() for r in caplog.records)

    def mode_bukan_gpu():
        monkeypatch.setattr(autolabel.olah_gpu, "MODE", "cpu")
        monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: False)
    assert "ANNOTATE_OLAH" in sebab(mode_bukan_gpu)

    # Jalur "training aktif" TIDAK LAGI menuju CPU: ia menolak permintaannya.
    # Alasannya tetap wajib disebut, cuma lewat pengecualian, bukan log CPU.
    def training_sesak():
        monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu")
        monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: True)
        monkeypatch.setattr(autolabel.gpu_sinyal, "vram_bebas_mib", lambda: 400)
    training_sesak()
    with pytest.raises(autolabel.GpuPenuh) as e:
        autolabel._boleh_gpu_osam("sam2:small")
    assert "training" in str(e.value).lower()

    def cuda_hilang():
        monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: False)
        monkeypatch.setattr(autolabel.gpu_sinyal, "vram_bebas_mib", lambda: 8000)
        t.cuda.is_available = staticmethod(lambda: False)
    assert "CUDA tak tersedia" in sebab(cuda_hilang)

    def pemeriksaan_meledak():
        t.cuda.is_available = staticmethod(lambda: True)
        def meledak():
            raise RuntimeError("driver hilang")
        t.cuda.mem_get_info = staticmethod(meledak)
    assert "pemeriksaan GPU gagal" in sebab(pemeriksaan_meledak)


def test_model_di_luar_daftar_gpu_juga_menyebut_alasannya(monkeypatch, caplog):
    import logging
    import sys

    from app.services import autolabel

    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu")
    monkeypatch.setattr(autolabel, "OSAM_GPU", False)
    kelas = type("T", (), {})
    t = kelas(); t.cuda = kelas()
    t.cuda.is_available = staticmethod(lambda: True)
    monkeypatch.setitem(sys.modules, "torch", t)
    with caplog.at_level(logging.INFO, logger="labelapp.autolabel"):
        assert autolabel._boleh_gpu_osam("model-asing") is False
    assert any("OSAM_GPU_KECIL" in r.getMessage() for r in caplog.records)


def test_pid_kosong_tak_pernah_jadi_pid_sendiri(monkeypatch, tmp_path):
    """Penanda ini dibaca SELURUH instalasi di mesin, termasuk prod.

    Dulu pid yang kosong diam-diam diganti pid proses sendiri. Di jalur
    peluncuran training, pid sendiri adalah proses APLIKASI, bukan
    trainingnya, jadi penandanya bertahan selama aplikasi hidup dan setiap
    klik SAM di seluruh mesin mengalah ke CPU untuk training yang sudah lama
    selesai. Itu benar-benar terjadi: prod melambat berjam-jam karena penanda
    yang ditulis proses lain.
    """
    from app.services import gpu_sinyal

    monkeypatch.setattr(gpu_sinyal, "_MARKER", tmp_path / "penanda.json")
    gpu_sinyal.tandai_latih(None)
    assert not gpu_sinyal._MARKER.exists(), "pid kosong tak boleh ditulis"
    gpu_sinyal.tandai_latih(0)
    assert not gpu_sinyal._MARKER.exists()
    gpu_sinyal.tandai_latih(1)
    assert not gpu_sinyal._MARKER.exists(), "pid 1 (init) tak pernah training"
    assert gpu_sinyal.latih_aktif() is False

    gpu_sinyal.tandai_latih(os.getpid())        # pid sungguhan -> ditulis
    assert gpu_sinyal._MARKER.exists()
    assert gpu_sinyal.latih_aktif() is True
    gpu_sinyal.lepas_latih()


def test_suite_tak_pernah_menyentuh_penanda_mesin():
    """Penjaga: fixture di conftest harus mengarahkan penanda ke tmp_path.

    Tanpa itu, menjalankan suite di mesin ini membuat PROD mengira ada
    training dan mengirim semua klik SAM ke CPU selama suite berjalan.
    """
    import tempfile

    from app.services import gpu_sinyal

    bawaan = pathlib.Path(tempfile.gettempdir()) / "labelapp-latih-gpu-aktif.json"
    assert gpu_sinyal._MARKER != bawaan, \
        "suite sedang memakai penanda milik seluruh mesin"


def test_pelepasan_dua_langkah_bongkar_dulu_baru_tutup(monkeypatch):
    """Membongkar satu model itu murah tetapi di mesin ini tak membebaskan
    apa pun: terukur 2,22 -> 2,25 GB, sebab ONNX Runtime menahan VRAM selama
    prosesnya hidup. Menutup seluruh klien membebaskan sungguhan, tetapi
    semua model ikut dimuat dari nol.

    Jadi yang murah dicoba dulu, dan yang mahal hanya kalau terpaksa.
    """
    import sys

    from app.services import autolabel

    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu")
    monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: False)
    # VRAM bebas dipalsukan: uji ini soal LOGIKA perutean, bukan soal
    # kartu yang sedang dipakai. Tanpa baris ini ia ditolak gerbang
    # VRAM sungguhan begitu ada training berjalan, dan gerbang
    # deploy jadi tersandera beban yang tak ada hubungannya.
    # Dipasang PER UJI, bukan global: uji yang benar-benar
    # melakukan inferensi harus tetap melihat kartu apa adanya.
    monkeypatch.setattr(autolabel.gpu_sinyal, "vram_bebas_mib", lambda: 6000)
    monkeypatch.setattr(autolabel, "OSAM_GPU", False)
    monkeypatch.setattr(autolabel.osam_api, "baru", lambda: True)
    monkeypatch.setattr(autolabel.osam_api, "residen", lambda: "sam2:large")
    monkeypatch.setattr(autolabel.osam_api, "residen_gpu", lambda: True)

    urut, keadaan = [], {"bebas": 1_000_000_000}
    kelas = type("T", (), {})
    t = kelas(); t.cuda = kelas()
    t.cuda.is_available = staticmethod(lambda: True)
    t.cuda.empty_cache = staticmethod(lambda: None)
    t.cuda.mem_get_info = staticmethod(lambda: (keadaan["bebas"], 8_200_000_000))
    monkeypatch.setitem(sys.modules, "torch", t)

    # Membongkar tak membebaskan apa pun -> harus berlanjut ke tutup().
    def bongkar(model, gpu=True):
        urut.append("bongkar")
        return ["sam2:large"]

    def tutup():
        urut.append("tutup")
        keadaan["bebas"] = 7_000_000_000
        return True

    monkeypatch.setattr(autolabel.osam_api, "lepas_selain", bongkar)
    monkeypatch.setattr(autolabel.osam_api, "tutup", tutup)
    assert autolabel._boleh_gpu_osam("sam3:latest") is True
    assert urut == ["bongkar", "tutup"], urut

    # Kalau membongkar SUDAH cukup, server model tak boleh ikut dimatikan.
    urut.clear()
    keadaan["bebas"] = 1_000_000_000

    def bongkar_cukup(model, gpu=True):
        urut.append("bongkar")
        keadaan["bebas"] = 7_000_000_000
        return ["sam2:large"]

    monkeypatch.setattr(autolabel.osam_api, "lepas_selain", bongkar_cukup)
    assert autolabel._boleh_gpu_osam("sam3:latest") is True
    assert urut == ["bongkar"], "jangan matikan server kalau tak perlu"


def test_dua_model_residen_tak_saling_menjatuhkan(monkeypatch):
    """Dua orang memakai model BERBEDA bergantian, keduanya sudah di GPU.

    Yang diminta harus langsung dipakai tanpa dimintai ruang baru. Dulu
    pemeriksaannya memakai catatan "model terakhir dipakai", dan satu catatan
    tak bisa mewakili dua model residen: yang diminta selalu bukan yang
    terakhir, jadi selalu dianggap belum ada, dimintai 3,3 GB, lalu server
    modelnya ditutup dan KEDUANYA dimuat dari nol. Di log prod itu terbaca
    sebagai pemuatan berpasangan tiap 15 sampai 20 detik.
    """
    import sys

    from app.services import autolabel

    monkeypatch.setattr(autolabel.olah_gpu, "MODE", "gpu")
    monkeypatch.setattr(autolabel.gpu_sinyal, "latih_aktif", lambda: False)
    # VRAM bebas dipalsukan: uji ini soal LOGIKA perutean, bukan soal
    # kartu yang sedang dipakai. Tanpa baris ini ia ditolak gerbang
    # VRAM sungguhan begitu ada training berjalan, dan gerbang
    # deploy jadi tersandera beban yang tak ada hubungannya.
    # Dipasang PER UJI, bukan global: uji yang benar-benar
    # melakukan inferensi harus tetap melihat kartu apa adanya.
    monkeypatch.setattr(autolabel.gpu_sinyal, "vram_bebas_mib", lambda: 6000)
    monkeypatch.setattr(autolabel, "OSAM_GPU", False)
    monkeypatch.setattr(autolabel.osam_api, "baru", lambda: True)
    # Keduanya termuat; sisa VRAM SENGAJA di bawah ambang mana pun.
    monkeypatch.setattr(autolabel.osam_api, "termuat_di_gpu",
                        lambda: {"sam2:large", "sam3:latest"})
    ditutup = []
    monkeypatch.setattr(autolabel.osam_api, "tutup",
                        lambda: ditutup.append(True))
    monkeypatch.setattr(autolabel.osam_api, "lepas_selain",
                        lambda m, gpu=True: ditutup.append("bongkar"))

    kelas = type("T", (), {})
    t = kelas(); t.cuda = kelas()
    t.cuda.is_available = staticmethod(lambda: True)
    t.cuda.empty_cache = staticmethod(lambda: None)
    t.cuda.mem_get_info = staticmethod(lambda: (500_000_000, 8_200_000_000))
    monkeypatch.setitem(sys.modules, "torch", t)

    for m in ("sam3:latest", "sam2:large", "sam3:latest", "sam2:large"):
        assert autolabel._boleh_gpu_osam(m) is True, m
    assert ditutup == [], \
        "model yang sudah di GPU tak boleh memicu pembongkaran apa pun"


def test_penanda_tak_dihapus_oleh_training_lain_yang_selesai():
    """Training yang selesai TIDAK boleh menghapus penanda milik training
    berikutnya yang sudah mengantre.

    Urutannya begini di mesin nyata: training B di-spawn selagi A masih
    melatih, jadi aplikasi sudah menulis penanda ber-pid B, sedangkan GPU
    masih dipegang A dan B menunggu di flock. Dulu `lepas_latih()` milik A
    menghapus penanda itu tanpa memeriksa siapa pemiliknya, sehingga B melatih
    TANPA penanda sama sekali: SAM mengira GPU kosong, mengambil VRAM, dan
    training B tiba-tiba kehabisan memori di tengah jalan.
    """
    _bersihkan()
    pid_b = os.getpid()                      # "training berikutnya" (hidup)
    gpu_sinyal.tandai_latih(pid_b)
    pid_a = 2 ** 30                          # "training yang baru selesai"
    gpu_sinyal.lepas_latih(pid_a)
    assert gpu_sinyal._MARKER.exists(), "penanda milik B ikut terhapus"
    assert gpu_sinyal.latih_aktif() is True
    # Pemiliknya sendiri tetap boleh melepas.
    gpu_sinyal.lepas_latih(pid_b)
    assert not gpu_sinyal._MARKER.exists()
    _bersihkan()


def test_lepas_latih_tanpa_pid_tetap_menyapu_penanda_basi():
    """Pembersih penanda basi harus tetap bisa membuang penanda milik proses
    yang sudah mati, jadi bentuk tanpa argumen tidak boleh ikut dijaga."""
    _bersihkan()
    gpu_sinyal.tandai_latih(2 ** 30)
    assert gpu_sinyal._MARKER.exists()
    gpu_sinyal.lepas_latih()
    assert not gpu_sinyal._MARKER.exists()
    _bersihkan()


def test_subproses_training_menandai_penanda_dengan_pid_sendiri():
    """latih_jalan HARUS menyebut pid saat menegaskan ulang penanda.

    Pemanggilan tanpa argumen ditolak penjaga di gpu_sinyal, jadi bentuk lama
    `gpu_sinyal.tandai_latih()` membuat penegasan ulang sesudah flock tidak
    pernah terjadi -- yang tersisa di log cuma peringatan, tiap training.
    """
    import re
    sumber = pathlib.Path(gpu_sinyal.__file__).with_name("latih_jalan.py").read_text()
    # Komentar dibuang dulu: di berkas itu ada catatan sejarah yang MENGUTIP
    # bentuk lama `gpu_sinyal.tandai_latih()`, dan kutipan bukan panggilan.
    sumber = "\n".join(b.split("#", 1)[0] for b in sumber.splitlines())
    for nama in ("tandai_latih", "lepas_latih"):
        assert f"gpu_sinyal.{nama}(" in sumber, \
            f"latih_jalan tak lagi memanggil {nama}"
        kosong = re.search(rf"gpu_sinyal\.{nama}\(\s*\)", sumber)
        assert not kosong, \
            f"gpu_sinyal.{nama}() dipanggil tanpa pid di latih_jalan.py"
