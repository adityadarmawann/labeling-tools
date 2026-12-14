"""
Jenis GPU diminta EKSPLISIT, tidak diserahkan ke bawaan Kaggle.

TEMUANNYA. `AKSELERATOR` sudah ada di modul sejak lama tetapi TIDAK PERNAH
DIPAKAI: metadata kernel hanya mengirim `enable_gpu: True`, sehingga jenis
perangkat ditentukan bawaan Kaggle. Kebetulan bawaannya sama dengan yang
diinginkan user (T4 x2), jadi tidak ada yang rusak -- tetapi menggantungkan
pilihan perangkat pada bawaan pihak lain berarti ia bisa berubah sepihak
tanpa satu baris pun di sini ikut berubah, dan tidak ada cara menyetelnya.

NILAINYA BUKAN TEBAKAN. Medan yang benar `machine_shape` (ditemukan di
kaggle_api_extended.py: `request.machine_shape = acc if acc else
meta_data["machine_shape"]`), dan nilainya dibaca BALIK dari server lewat
`kernels pull -m` pada kernel yang sedang berjalan: server menjawab
"NvidiaTeslaT4". Di Kaggle itulah opsi T4 x2, satu-satunya opsi T4 yang ada.
"""
from app.services import latih_kaggle as k


def test_metadata_kernel_meminta_akselerator():
    m = k._meta_kernel("u", "slug", "main.py", ["u/ds"])
    assert m["machine_shape"] == k.AKSELERATOR
    assert m["enable_gpu"] is True


def test_bawaannya_t4_x2():
    """Yang dipakai user, dan ejaannya persis seperti jawaban server."""
    assert k.AKSELERATOR == "NvidiaTeslaT4"


def test_bisa_disetel_lewat_env(monkeypatch):
    """Supaya pindah perangkat tidak perlu menyunting kode."""
    import importlib
    monkeypatch.setenv("LABELAPP_KAGGLE_GPU", "NvidiaTeslaP100")
    ulang = importlib.reload(k)
    try:
        assert ulang.AKSELERATOR == "NvidiaTeslaP100"
        assert ulang._meta_kernel("u", "s", "m.py", [])["machine_shape"] \
            == "NvidiaTeslaP100"
    finally:
        monkeypatch.delenv("LABELAPP_KAGGLE_GPU", raising=False)
        importlib.reload(k)


def test_konstanta_tidak_mati_lagi():
    """Penjaga langsung terhadap cacat yang ditemukan: konstanta yang ada tapi
    tak pernah dipakai."""
    from pathlib import Path
    src = Path(k.__file__).read_text(encoding="utf-8")
    # muncul di definisi DAN sekurangnya satu kali sebagai pemakaian
    assert src.count("AKSELERATOR") >= 3, "AKSELERATOR tidak dipakai di mana pun"
    assert '"machine_shape": AKSELERATOR' in src
