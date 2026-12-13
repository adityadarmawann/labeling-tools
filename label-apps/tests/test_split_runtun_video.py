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


# ============================================================
# PEMBAGIAN: tiap split harus kebagian KEDUA jenis sumber
# ============================================================
# Mengelompokkan video dengan benar saja belum cukup. Dengan 10 grup video
# yang totalnya cuma 1,9% dataset, pembagi masih bisa menaruh kesepuluhnya di
# satu sisi: tidak ada yang melarangnya, dan rasio totalnya tetap tampak
# wajar. Karena itu jenis sumber dibelah sebagai kolam terpisah, persis
# seperti contoh negatif.

KELAS = ("pet_ades", "pet_coca-cola", "pet_fanta", "pet_frestea",
         "pet_minute-maid", "pet_nutriboost", "pet_powerade", "pet_sprite")


class _Nama(str):
    @property
    def name(self) -> str:
        return str(self)


def _butir(nama: str, *label: str) -> dict:
    return {"img": _Nama(nama), "shapes": [{"label": x} for x in label]}


def _dataset_campuran() -> list[dict]:
    """Bentuk yang sama dengan projek coca-cola: katalog menenggelamkan video."""
    items = []
    for j, (v, n) in enumerate(FRAME.items()):
        for i in range(1, n + 1):
            items.append(_butir(f"VID-20261113-{v}-{i:03d}.jpg",
                                KELAS[(j + i) % len(KELAS)]))
    # 3.500 foto katalog dalam 350 sesi (10 varian per sesi, seperti sumbernya).
    for sesi in range(350):
        for k in range(10):
            items.append(_butir(
                f"produk_g202612{7 + sesi // 100:02d}-"
                f"{10 + sesi // 60:02d}{sesi % 60:02d}{k:02d}-312_orig.jpg",
                KELAS[sesi % len(KELAS)]))
    return items


def _porsi_video(r, items) -> dict:
    out = {}
    for s, nama in ((s, [n for n, x in r["peta"].items() if x == s])
                    for s in ("train", "valid", "test")):
        vid = sum(1 for n in nama if n.upper().startswith("VID-"))
        out[s] = {"n": len(nama), "video": vid,
                  "pct_video": 100.0 * vid / max(len(nama), 1)}
    return out


def test_kedua_jenis_sumber_sampai_ke_setiap_split():
    items = _dataset_campuran()
    r = split.rencanakan(items, (0.8, 0.1, 0.1), pakai_dhash=False)
    p = _porsi_video(r, items)
    assert r["n_runtun"] == 10, r["n_runtun"]
    for s in ("train", "valid", "test"):
        assert p[s]["video"] > 0, (s, p)                 # frame video ada
        assert p[s]["video"] < p[s]["n"], (s, p)         # katalog juga ada
    # Tidak ada split yang jadi nyaris satu dunia saja.
    for s in ("valid", "test"):
        assert p[s]["pct_video"] < 60.0, (s, p)


def test_frame_video_terbagi_menurut_rasio_yang_diminta():
    items = _dataset_campuran()
    r = split.rencanakan(items, (0.8, 0.1, 0.1), pakai_dhash=False)
    j = r["jenis"]
    tot = sum(x["runtun"] for x in j.values())
    assert tot == 800, j
    # 10 video, rasio 80:10:10 -> kira-kira 8:1:1 video. Grupnya tidak boleh
    # dipecah, jadi yang diuji besarannya, bukan angka persisnya.
    assert 0.55 <= j["train"]["runtun"] / tot <= 0.95, j
    for s in ("valid", "test"):
        assert j[s]["runtun"] >= 20, (s, j)


def test_sesi_tetap_tidak_menyeberang_split():
    """Perlindungan anti-bocor tidak boleh ditukar demi keseimbangan jenis."""
    items = _dataset_campuran()
    r = split.rencanakan(items, (0.8, 0.1, 0.1), pakai_dhash=False)
    runtun = split.prefiks_runtun([it["img"].name for it in items])
    dimana = {}
    for nama, s in r["peta"].items():
        dimana.setdefault(split.kunci_sesi(nama, r["granularitas"], runtun),
                          set()).add(s)
    bocor = {k: v for k, v in dimana.items() if len(v) > 1}
    assert not bocor, list(bocor.items())[:5]


def test_video_yang_terlalu_besar_dijelaskan_apa_adanya():
    """Satu video yang memuat lebih dari MAKS_GRUP dataset harus DIBERITAHU.

    Grupnya memang dibubarkan jadi per-gambar, sebab menjaganya utuh membuat
    rasio mustahil. Yang tidak boleh terjadi: pembubaran itu dijelaskan
    sebagai "berkas hasil unduhan atau penamaan massal", seperti pesan lama.
    Sebabnya berbeda, dan perbaikannya juga berbeda: rekam video yang lebih
    banyak dan lebih pendek.
    """
    items = [_butir(f"VID-20261113-WA0009-{i:03d}.jpg", KELAS[i % 8])
             for i in range(1, 301)]
    items += [_butir(f"produk_g20261207-{10 + i // 60:02d}{i % 60:02d}00-312.jpg",
                     KELAS[i % 8]) for i in range(300)]
    r = split.rencanakan(items, (0.8, 0.1, 0.1), pakai_dhash=False)
    assert r["n_runtun"] == 1, r["n_runtun"]       # dikenali
    assert r["runtun_utuh"] == 0, r["runtun_utuh"]  # tapi dibubarkan
    assert r["gambar_runtun"] == 300, r["gambar_runtun"]
    pesan = " | ".join(r["peringatan"])
    assert "1 runtun" in pesan, r["peringatan"]
    assert "unduhan" not in pesan, r["peringatan"]


def test_tanpa_runtun_kolamnya_persis_seperti_dulu():
    """Dataset tanpa frame video tidak boleh berubah pembagiannya."""
    items = [_butir(f"produk_g20261207-{10 + i // 60:02d}{i % 60:02d}00-312.jpg",
                    KELAS[i % 8]) for i in range(400)]
    grup, kc = [], []
    nama = [it["img"].name for it in items]
    peta = {}
    for i, x in enumerate(nama):
        peta.setdefault(split.kunci_sesi(x, "menit"), []).append(i)
    grup = list(peta.values())
    lama = split._bagikan(grup, items, (0.8, 0.1, 0.1))
    baru = split._bagikan(grup, items, (0.8, 0.1, 0.1), [False] * len(items))
    assert {k: sorted(v) for k, v in lama.items()} == \
           {k: sorted(v) for k, v in baru.items()}


# ============================================================
# KEUMUMAN: aturannya tidak boleh terikat projek coca-cola
# ============================================================
# Angka di uji-uji atas disalin dari projek coca-cola karena di situ masalahnya
# TERUKUR, bukan karena aturannya dibuat untuk projek itu. Uji di bawah
# memastikan hal itu: prefiks apa saja, pemisah apa saja, lebar angka apa saja.

def test_prefiks_apa_saja_bukan_hanya_nama_whatsapp():
    kasus = {
        "cctv-gudang-pagi": 30,      # kamera pengawas
        "rekaman-mesin-rvm": 25,     # nama bebas dari pengguna
        "a": 12,                     # prefiks satu huruf
        "uji.coba (2)-bagian": 9,    # tanda baca di prefiks
    }
    nama = [f"{pre}-{i:03d}.jpg" for pre, n in kasus.items()
            for i in range(1, n + 1)]
    assert split.prefiks_runtun(nama) == frozenset(kasus), \
        sorted(split.prefiks_runtun(nama))
    for pre in kasus:
        assert split.kunci_sesi(f"{pre}-001.jpg", "menit",
                                split.prefiks_runtun(nama)) == f"vid:{pre}"


def test_pemisah_garis_bawah_ikut_terbaca():
    """Alat ekstraksi lain memakai `_`, bukan `-`."""
    nama = [f"rekaman_{i:04d}.jpg" for i in range(1, 15)]
    r = split.prefiks_runtun(nama)
    assert r == frozenset({"rekaman"}), sorted(r)
    assert split.kunci_sesi("rekaman_0007.jpg", "menit", r) == "vid:rekaman"


def test_lebar_angka_bebas():
    """`_nama_bebas` memakai lebar max(3, len(str(total))); yang lain bisa lain."""
    for lebar in (3, 4, 5, 6):
        nama = [f"klip-{i:0{lebar}d}.jpg" for i in range(1, 12)]
        assert split.prefiks_runtun(nama) == frozenset({"klip"}), lebar


def test_dua_angka_belum_dianggap_runtun():
    """Batas 3 angka itu konvensi `_nama_bebas`; di bawah itu terlalu mudah
    tertukar dengan nama biasa seperti `laporan-12`."""
    nama = [f"laporan-{i:02d}.jpg" for i in range(10, 30)]
    assert split.prefiks_runtun(nama) == frozenset()


def test_dua_runtun_berbeda_tidak_pernah_disatukan():
    """Inti perbaikannya, diuji tanpa menyebut video sama sekali."""
    nama = ([f"sesi-pagi-{i:03d}.jpg" for i in range(1, 21)]
            + [f"sesi-malam-{i:03d}.jpg" for i in range(1, 21)])
    r = split.prefiks_runtun(nama)
    kunci = {split.kunci_sesi(x, "menit", r) for x in nama}
    assert kunci == {"vid:sesi-pagi", "vid:sesi-malam"}, sorted(kunci)


def test_kode_tidak_memuat_nama_khas_satu_projek():
    """Penjaga: tidak boleh ada literal nama projek di LOGIKA split.

    Kalau nanti ada yang menambal dengan mencocokkan "VID-" atau "WA",
    perbaikannya berhenti berlaku untuk projek berikutnya.

    Diperiksa dengan `ast`, bukan cari-teks: docstring dan komentar JUSTRU
    harus boleh menyebut projek tempat masalahnya terukur, sebab di situlah
    buktinya tercatat. Yang dilarang hanya literal yang ikut dieksekusi.
    """
    import ast
    from pathlib import Path
    pohon = ast.parse(Path(split.__file__).read_text())
    dok = set()
    for n in ast.walk(pohon):
        if not isinstance(n, (ast.Module, ast.FunctionDef,
                              ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        b0 = n.body[0] if n.body else None
        if (isinstance(b0, ast.Expr) and isinstance(b0.value, ast.Constant)
                and isinstance(b0.value.value, str)):
            dok.add(id(b0.value))
    teks = [n.value for n in ast.walk(pohon)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in dok]
    assert teks, "tidak ada literal teks yang terbaca, ujinya hampa"
    for haram in ("VID", "WA00", "coca-cola", "pet_", "frestea", "ades"):
        kena = [t for t in teks if haram in t]
        assert not kena, f"{haram!r} dipakai di logika split: {kena[:3]}"
