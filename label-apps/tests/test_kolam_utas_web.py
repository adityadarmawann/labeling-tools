"""Kolam utas web harus lebih besar daripada bawaan Python.

Seluruh pekerjaan berkas di aplikasi ini lewat asyncio.to_thread, dan semua
berbagi satu kolam bawaan sebesar min(32, inti + 4) -- 16 utas di mesin 12
inti. Pada 10 Desember 2026 belasan permintaan menunggu kunci satu projek
besar, kolamnya habis, dan permintaan projek LAIN ikut mengantre sampai 90
detik meski projeknya senggang:

    10:23:49  GET /   : 90.16 dtk      <- projek lain, tak ada apa pun
    10:23:49  GET /   : 89.10 dtk         yang sedang dikerjakan di sana

Gejalanya khas dan itu yang membedakannya dari "memang berat": permintaan
yang DIMULAI pada detik berbeda SELESAI pada detik yang sama.
"""
from __future__ import annotations

import os


def test_kolam_dinaikkan_dan_bisa_diatur(lingkungan):
    """Dibaca dari lifespan yang benar-benar dijalankan, bukan dari sumbernya."""
    import asyncio

    import anyio.to_thread

    from app.main import create_app

    app = create_app()
    hasil = {}

    async def jalankan():
        async with app.router.lifespan_context(app):
            loop = asyncio.get_running_loop()
            ex = loop._default_executor                      # noqa: SLF001
            hasil["kolam"] = getattr(ex, "_max_workers", 0) if ex else 0
            hasil["anyio"] = (anyio.to_thread
                              .current_default_thread_limiter().total_tokens)

    asyncio.run(jalankan())

    bawaan = min(32, (os.cpu_count() or 1) + 4)
    assert hasil["kolam"] > bawaan, \
        f"kolam to_thread {hasil['kolam']} tidak lebih besar daripada {bawaan}"
    assert hasil["kolam"] >= 32
    assert hasil["anyio"] == hasil["kolam"], \
        "titik akhir `def` biasa lewat kolam anyio; batasnya harus ikut"


def test_bisa_diatur_lewat_env(lingkungan, monkeypatch):
    """Angka yang tak bisa diubah tanpa deploy bukan angka yang bisa disetel
    saat sedang macet."""
    import asyncio

    from app.main import create_app

    monkeypatch.setenv("LABELAPP_UTAS_WEB", "37")
    app = create_app()
    hasil = {}

    async def jalankan():
        async with app.router.lifespan_context(app):
            ex = asyncio.get_running_loop()._default_executor   # noqa: SLF001
            hasil["kolam"] = ex._max_workers                    # noqa: SLF001

    asyncio.run(jalankan())
    assert hasil["kolam"] == 37


def test_batas_cpu_tidak_ikut_dinaikkan():
    """Menaikkan kolam utas TIDAK boleh berarti menaikkan pekerjaan CPU.

    Yang dibeli hanya kemampuan menunggu bersamaan. Batas pembuatan versi dan
    utas cv2/torch punya tempatnya sendiri dan harus tetap di sana, sebab
    menjalankan dua puluh pembuatan versi serentak di dua belas inti bukan
    lebih cepat melainkan lebih lambat untuk semua orang.
    """
    import pathlib
    src = pathlib.Path("app/main.py").read_text()
    i = src.index("LABELAPP_UTAS_WEB")
    blok = src[max(0, i - 2000):i]
    assert "batasi_utas" in blok, "batas utas cv2/torch hilang dari lifespan"
