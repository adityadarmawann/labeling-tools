"""
SAM 3 dan training lokal harus bisa jalan BERSAMA, dan tidak boleh ada yang OOM.

APA YANG DIUKUR, BUKAN DITEBAK
------------------------------
Kebijakan lama menurunkan SAM ke CPU setiap kali training lokal berjalan,
dengan anggapan VRAM 8 GB tidak muat untuk keduanya. Anggapan itu tidak pernah
diukur. Ketika diukur (14 Desember 2026, RTX 3060 Ti 8 GB, sesi SAM 3 tetap
penuh di GPU sebesar 3.798 MiB):

    tugas     batch   puncak training   total GPU terpakai
    detect     16        2.660 MiB         4.654 / 8.192
    detect     32        3.422 MiB         4.632 / 8.192
    segment    16        3.354 MiB         4.658 / 8.192
    segment    32        3.410 MiB         4.644 / 8.192

Keduanya muat dengan sisa ~3,5 GB. Dan penurunan ke CPU bukan cuma sia-sia, ia
merugikan: inferensi SAM di CPU memakan lebih dari 150% CPU, berebut dengan
worker dataloader pada mesin yang sedang melatih.

YANG BENAR-BENAR MENGHABISKAN MESIN ADALAH RAM
----------------------------------------------
14 Desember 09:32 kernel mencatat `global_oom`, dipicu `pt_data_worker`, lalu
membunuh proses training ber-RSS 10,6 GB; `annotate.service` ikut mati dan
server tidak bisa diakses.

Penting: OOM itu datang di epoch ke-36 sesudah 19 jam, BUKAN saat start. Jadi
memorinya merayap naik, dan perkiraan statis tidak bisa menangkapnya. Diuji
terhadap kejadian itu, rumus "RAM label x jumlah proses" MELULUSKAN setelan
yang membuat hang. Karena itu penjagaan sesungguhnya ada di `ram_kritis`, yang
dipanggil berulang selagi training berjalan.
"""
import pytest

from app.services import gpu_sinyal as g


# ------------------------------------------------------------------
# alat ukur
# ------------------------------------------------------------------

def test_ram_dibaca_dari_MemAvailable(monkeypatch, tmp_path):
    """MemAvailable, bukan MemFree: yang kedua tidak menghitung cache yang bisa
    dilepas, jadi ia hampir selalu tampak mencekam dan akan menolak training
    yang sebenarnya muat."""
    f = tmp_path / "meminfo"
    f.write_text("MemTotal:       32000000 kB\n"
                 "MemFree:         1000000 kB\n"
                 "MemAvailable:   20971520 kB\n")
    monkeypatch.setattr(g, "Path", lambda *a: f)
    assert g.ram_tersedia_gb() == pytest.approx(20.0, abs=0.1)


def test_ram_tak_terbaca_tidak_mengarang(monkeypatch, tmp_path):
    kosong = tmp_path / "tidak-ada"
    monkeypatch.setattr(g, "Path", lambda *a: kosong)
    assert g.ram_tersedia_gb() is None


def test_label_per_gambar_sesuai_pengukuran():
    """detect v5: 61.749 gambar -> 0,71 GB. segment v4: 83.490 -> 0,83 GB."""
    assert g.ram_label_gb(61749) == pytest.approx(0.71, abs=0.15)
    assert g.ram_label_gb(83490) == pytest.approx(0.83, abs=0.15)
    assert g.ram_label_gb(0) == 0.0


# ------------------------------------------------------------------
# worker dipilih dari RAM, bukan dipatok
# ------------------------------------------------------------------

def test_worker_dikurangi_saat_ram_sempit():
    assert g.workers_muat(83490, 8, tersedia_gb=4.0) < 8


def test_worker_tidak_pernah_nol():
    """Menolak training karena RAM itu urusan cukup_ram, bukan fungsi ini."""
    assert g.workers_muat(500000, 8, tersedia_gb=1.0) == 1


def test_worker_tidak_melebihi_yang_diminta():
    assert g.workers_muat(100, 4, tersedia_gb=64.0) == 4


def test_tanpa_ukuran_ram_tidak_menghalangi(monkeypatch):
    monkeypatch.setattr(g, "ram_tersedia_gb", lambda: None)
    assert g.workers_muat(83490, 8) == 8


# ------------------------------------------------------------------
# pemeriksaan awal: kasar, dan tahu diri
# ------------------------------------------------------------------

def test_tolak_kalau_ram_sudah_di_bawah_lantai():
    ok, kata = g.cukup_ram(1000, 2, tersedia_gb=2.0)
    assert ok is False and "server" in kata


def test_tolak_kalau_label_saja_sudah_lebih_besar():
    ok, kata = g.cukup_ram(900000, 8, tersedia_gb=6.0)
    assert ok is False and "Label saja" in kata


def test_tidak_menolak_yang_wajar():
    assert g.cukup_ram(61749, 4, tersedia_gb=20.0)[0] is True


# ------------------------------------------------------------------
# penjagaan sesungguhnya: diperiksa BERULANG saat training berjalan
# ------------------------------------------------------------------

def test_kritis_saat_ram_menipis():
    kritis, kata = g.ram_kritis(tersedia_gb=1.5)
    assert kritis is True
    assert "dihentikan rapi" in kata and "bobotnya" in kata


def test_tidak_kritis_saat_lega():
    assert g.ram_kritis(tersedia_gb=20.0)[0] is False


def test_kritis_tidak_menebak_saat_tak_terukur(monkeypatch):
    monkeypatch.setattr(g, "ram_tersedia_gb", lambda: None)
    assert g.ram_kritis()[0] is False


# ------------------------------------------------------------------
# SAM: tidak pernah dijatuhkan ke CPU
# ------------------------------------------------------------------

def test_sam_tetap_di_gpu_saat_vram_cukup(monkeypatch):
    """Inilah perubahan intinya: training berjalan, dan SAM TETAP di GPU."""
    monkeypatch.setattr(g, "vram_bebas_mib", lambda: 4026)
    monkeypatch.setattr(g, "latih_aktif", lambda: True)
    boleh, kata = g.sam_boleh_gpu(butuh_mib=0)
    assert boleh is True and kata == ""


def test_training_yang_sudah_jalan_tidak_dihitung_dua_kali(monkeypatch):
    """CACAT NYATA, TERTANGKAP DI PROD 14 Desember 2026 pukul 17:33.

    Versi pertama penjaga ini menuntut sebesar PUNCAK training (3.600 MiB)
    tetap bebas, padahal training yang sedang berjalan SUDAH memegang
    memorinya dan angka sisa-bebas sudah memperhitungkannya. Hitungannya
    ganda.

    Keadaan nyata saat itu: SAM 3 memegang 3.776 MiB, training batch 8
    memegang 1.566 MiB, total 5.570 dari 8.192 MiB, sisa 2.622 MiB. Keduanya
    berdampingan dengan BAIK. Tetapi penjaganya menolak klik SAM terus-
    menerus dengan alasan "VRAM tinggal 2622 MiB, perlu 3600" -- menghalangi
    persis keadaan yang ingin dicapai.
    """
    monkeypatch.setattr(g, "vram_bebas_mib", lambda: 2622)
    monkeypatch.setattr(g, "latih_aktif", lambda: True)
    boleh, kata = g.sam_boleh_gpu(butuh_mib=0)
    assert boleh is True, f"keadaan sehat ditolak: {kata}"


def test_sesi_yang_sudah_termuat_tidak_meminta_vram_baru(monkeypatch):
    """`butuh_mib` itu VRAM TAMBAHAN, bukan ukuran model. Sesi SAM yang sudah
    termuat tidak meminta apa-apa lagi."""
    monkeypatch.setattr(g, "vram_bebas_mib", lambda: 900)
    monkeypatch.setattr(g, "latih_aktif", lambda: True)
    assert g.sam_boleh_gpu(butuh_mib=0)[0] is True
    assert g.sam_boleh_gpu(butuh_mib=3800)[0] is False


def test_sam_ditolak_bukan_diturunkan_ke_cpu(monkeypatch):
    """Kalau VRAM memang tidak cukup, permintaannya DITOLAK dan training
    didahulukan. Jawabannya tidak pernah 'pakai CPU saja': SAM di CPU memakan
    lebih dari 150% CPU dan menyeret mesin yang sedang melatih."""
    monkeypatch.setattr(g, "vram_bebas_mib", lambda: 500)
    monkeypatch.setattr(g, "latih_aktif", lambda: True)
    boleh, kata = g.sam_boleh_gpu(butuh_mib=0)
    assert boleh is False
    assert "didahulukan" in kata
    assert "cpu" not in kata.lower(), "jangan pernah menyarankan CPU"


def test_tanpa_training_sam_bebas_pakai_gpu(monkeypatch):
    monkeypatch.setattr(g, "vram_bebas_mib", lambda: 1200)
    monkeypatch.setattr(g, "latih_aktif", lambda: False)
    assert g.sam_boleh_gpu()[0] is True


def test_vram_tak_terukur_tidak_menghalangi(monkeypatch):
    monkeypatch.setattr(g, "vram_bebas_mib", lambda: None)
    monkeypatch.setattr(g, "latih_aktif", lambda: True)
    assert g.sam_boleh_gpu()[0] is True
