"""
Penolakan SAM diberitahukan dengan jelas, bukan disembunyikan.

LATAR BELAKANG. Dulu, ketika training lokal berjalan, SAM diam-diam
diturunkan ke CPU. Orang di depan kanvas tidak pernah diberi tahu apa pun;
yang dirasakan cuma klik yang tiba-tiba memakan 20 sampai 35 detik (satu kali
terukur 316 detik) tanpa sebab yang terlihat. Dan penurunan itu sendiri yang
merusak: inferensi SAM di CPU memakan lebih dari 150% CPU di atas beban
training, dan 14 Desember 2026 kombinasi itu menghabiskan RAM mesin sampai
`global_oom` jam 09:32:31, membuat seluruh server tidak bisa diakses.

Sekarang SAM tidak pernah diturunkan ke CPU. Kalau VRAM memang tidak cukup,
permintaannya ditolak dan orangnya diberi tahu dengan popup yang menjelaskan
sebabnya dan apa yang bisa dilakukan.
"""
import pathlib

AKAR = pathlib.Path(__file__).resolve().parents[1]
JS = (AKAR / "app" / "static" / "label.js").read_text(encoding="utf-8")
CSS = (AKAR / "app" / "static" / "label.css").read_text(encoding="utf-8")
ROUTER = (AKAR / "app" / "routers" / "annotate.py").read_text(encoding="utf-8")
AUTO = (AKAR / "app" / "services" / "autolabel.py").read_text(encoding="utf-8")


def test_server_menandai_keadaan_ini_tersendiri():
    """Supaya layar bisa membedakannya dari galat teknis biasa."""
    assert ROUTER.count('"gpu_penuh": True') >= 2, \
        "jalur klik SAM dan deteksi otomatis dua-duanya harus menandai"
    assert "GpuPenuh" in AUTO


def test_popup_dipakai_di_kedua_jalur():
    assert JS.count("popupGpuPenuh(j.error)") >= 2, \
        "klik SAM dan deteksi otomatis harus sama-sama memunculkan popup"
    assert "function popupGpuPenuh(" in JS


def test_popup_menjelaskan_sebab_dan_jalan_keluar():
    i = JS.index("function popupGpuPenuh(")
    blok = JS[i:i + 3200]
    assert "GPU sedang dipakai training" in blok, "tidak menyebut sebabnya"
    assert "tidak dipindahkan ke CPU" in blok, "tidak menjelaskan kenapa bukan CPU"
    for jalan in ("Tunggu", "hentikan training", "manual"):
        assert jalan in blok, f"tidak menawarkan jalan keluar: {jalan}"


def test_alasan_dari_server_disisipkan_sebagai_teks():
    """Isinya datang dari server; menyisipkannya sebagai HTML membuka jalan
    penyuntikan markup."""
    i = JS.index("function popupGpuPenuh(")
    blok = JS[i:i + 3200]
    assert ".textContent =" in blok
    assert "lb-gpu-teknis').innerHTML" not in blok


def test_popup_bisa_ditutup_tiga_cara():
    """Dialog yang tidak bisa ditutup lebih menjengkelkan daripada tidak ada."""
    i = JS.index("function popupGpuPenuh(")
    blok = JS[i:i + 3200]
    assert "lb-gpu-ok').addEventListener('click'" in blok, "tombol"
    assert "e.target === tirai" in blok, "klik di luar kartu"
    assert "'Escape'" in blok, "tombol Esc"


def test_gayanya_ada_dan_memakai_warna_tema():
    assert ".lb-gpu-tirai" in CSS and ".lb-gpu-kartu" in CSS
    assert "var(--warn" in CSS, "tidak memakai warna peringatan dari tema"
    assert "aria-modal" in JS and "alertdialog" in JS, "tidak terbaca pembaca layar"
