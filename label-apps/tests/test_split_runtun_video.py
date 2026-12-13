"""
Frame dari video yang BERBEDA tidak boleh jadi satu sesi.

MASALAHNYA

Nama frame hasil ekstraksi video hanya memuat tanggal, tidak ada jam:
`VID-20261113-WA0009-048.jpg`. `_stempel` karena itu hanya menemukan
"20261113", dan `kunci_sesi` memulangkan `ts:20261113` untuk SEMUA frame dari
SEMUA video yang direkam hari itu.

Terukur pada projek coca-cola: 800 frame dari 10 video jadi SATU sesi. Sesi
itu memenuhi kuota valid sendirian, sehingga train berisi 99,93% foto katalog
(35.017 foto sumber) dan valid 96,68% frame video (669 frame). Model dilatih
pada satu jenis sumber lalu dinilai pada jenis yang lain. Akibatnya terlihat
di dua training sekaligus: loss latih turun bersih (L3: cls 4,100 ke 0,897)
sementara mAP validasi 0,000 selama epoch 2 sampai 9, dan di L1 mAP mandek
0,158 dengan presisi 0,86 lawan recall 0,16.

Angka di uji ini disalin dari dataset sungguhan itu.
"""
import pytest

from app.services import split

# 10 video, jumlah frame persis seperti di projek coca-cola.
FRAME = {"WA0009": 48, "WA0010": 42, "WA0011": 36, "WA0012": 103,
         "WA0013": 73, "WA0014": 113, "WA0015": 46, "WA0016": 51,
         "WA0017": 90, "WA0018": 198}


def _nama_video() -> list[str]:
    return [f"VID-20261113-{v}-{i:03d}.jpg"
            for v, n in FRAME.items() for i in range(1, n + 1)]


def _nama_katalog(n: int = 300) -> list[str]:
    """Foto katalog: stempel waktu LENGKAP, lalu milidetik, lalu varian.

    Angka terakhir (`-312`) itu milidetik, bukan nomor frame. Kalau aturan
    runtun tidak dibatasi pada nama tanpa jam, nama seperti ini bisa ikut
    tertangkap dan seluruh katalog runtuh jadi beberapa grup raksasa.
    """
    return [f"ades-1500ml_g20261207-13{i // 60:02d}{i % 60:02d}-312_{v}.jpg"
            for i in range(n) for v in ("orig", "rm10", "z30b")]


def test_sepuluh_video_jadi_sepuluh_sesi_bukan_satu():
    nama = _nama_video()
    assert len(nama) == 800
    r = split.prefiks_runtun(nama)
    assert len(r) == 10, sorted(r)
    kunci = {split.kunci_sesi(x, "menit", r) for x in nama}
    assert len(kunci) == 10, sorted(kunci)
    # Inti regresinya: tanpa runtun, kesepuluhnya satu sesi.
    assert len({split.kunci_sesi(x, "menit") for x in nama}) == 1


def test_tiap_sesi_memuat_tepat_satu_video():
    nama = _nama_video()
    r = split.prefiks_runtun(nama)
    for v, n in FRAME.items():
        anggota = [x for x in nama
                   if split.kunci_sesi(x, "menit", r) == f"vid:VID-20261113-{v}"]
        assert len(anggota) == n, (v, len(anggota), n)


def test_katalog_berstempel_jam_tidak_tersentuh():
    """Nama dengan jam tetap dikelompokkan stempel waktu, bukan runtun."""
    nama = _nama_katalog()
    assert split.prefiks_runtun(nama) == frozenset()
    for x in nama:
        assert split.kunci_sesi(x, "menit", frozenset()).startswith("ts:")


def test_runtun_butuh_cukup_banyak_frame():
    """Satu foto yang namanya kebetulan berakhir angka bukan runtun video."""
    sedikit = [f"catatan-rapat-{i:03d}.jpg" for i in range(split.MIN_RUNTUN - 1)]
    assert split.prefiks_runtun(sedikit) == frozenset()
    cukup = sedikit + [f"catatan-rapat-{split.MIN_RUNTUN:03d}.jpg"]
    assert split.prefiks_runtun(cukup) == frozenset({"catatan-rapat"})


def test_akhiran_tabrakan_nama_ikut_terbaca():
    """`ekstraksi._nama_bebas` menambah `-<k>` kalau namanya sudah terpakai."""
    nama = [f"klip-{i:03d}.jpg" for i in range(1, 12)] + ["klip-003-2.jpg"]
    r = split.prefiks_runtun(nama)
    assert r == frozenset({"klip"})
    assert split.kunci_sesi("klip-003-2.jpg", "menit", r) == "vid:klip"


def test_tanpa_runtun_perilakunya_sama_persis():
    """Pemanggil lama tidak boleh berubah hasilnya."""
    for x in ("VID-20261113-WA0009-048.jpg", "foto.jpg",
              "ades_20261207_133721.jpg", "IMG-0042.jpg"):
        assert split.kunci_sesi(x, "menit") == split.kunci_sesi(x, "menit",
                                                                frozenset())


def test_granularitas_melihat_grup_yang_sudah_pecah():
    """Laporan granularitas harus memakai pengelompokan yang BENAR-BENAR dipakai."""
    nama = _nama_video() + _nama_katalog()
    r = split.prefiks_runtun(nama)
    _g, lap_tanpa = split.pilih_granularitas(nama, (0.8, 0.1, 0.1))
    _g2, lap_dgn = split.pilih_granularitas(nama, (0.8, 0.1, 0.1), r)
    # 800 frame satu grup -> terpecah jadi paling besar 198.
    assert lap_tanpa["menit"]["terbesar"] == 800
    assert lap_dgn["menit"]["terbesar"] == 198, lap_dgn["menit"]
    assert lap_dgn["menit"]["sesi"] > lap_tanpa["menit"]["sesi"]


def test_pada_nama_berkas_coca_cola_sungguhan():
    from pathlib import Path
    D = Path("/home/paul/computer-vision/datasets/_unggahan/darma/coca-cola")
    if not D.is_dir():
        pytest.skip("projek coca-cola tidak ada di mesin ini")
    nama = sorted(p.name for p in D.glob("*.jpg"))
    r = split.prefiks_runtun(nama)
    assert len(r) == 10, sorted(r)
    sebelum = {split.kunci_sesi(x, "menit") for x in nama
               if x.upper().startswith("VID-")}
    sesudah = {split.kunci_sesi(x, "menit", r) for x in nama
               if x.upper().startswith("VID-")}
    assert len(sebelum) == 1 and len(sesudah) == 10, (sebelum, len(sesudah))
    # Foto katalog tidak boleh ikut tertarik ke runtun.
    assert not any(split.kunci_sesi(x, "menit", r).startswith("vid:")
                   for x in nama if not x.upper().startswith("VID-"))
