"""
Pita "model bekerja" di beranda: lima klip hasil model sungguhan.

KENAPA ADA TES INI. Pita ini satu-satunya bagian halaman yang isinya
BERKAS, bukan markup. Markup yang hilang langsung kelihatan saat halaman
dibuka; berkas yang hilang tidak. Yang tampil hanya kotak kosong berwarna
latar, halaman tetap 200, dan tak ada satu pun galat di log. Jadi yang
dijaga di sini bukan "ada bagian video di beranda", melainkan:

  - kelima klip DAN poster diamnya benar-benar ada dan benar-benar disajikan
  - tiap klip punya keterangan terbaca, bukan cuma gambar bergerak
  - atribut pemutarnya utuh

Atribut itu bukan kerapian. `muted` + `playsinline` yang hilang membuat
ponsel MENOLAK memutar sendiri (dan iOS malah membuka pemutar layar
penuh), sedangkan `preload="none"` yang hilang membuat kelima berkas ikut
diunduh di muatan pertama beranda -- halaman pertama yang dilihat calon
pemakai, lewat jaringan apa pun yang kebetulan ia punya.
"""
from __future__ import annotations

from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
VIDEO = AKAR / "app" / "static" / "video"
KLIP = ("sirsak", "pet", "logo", "frisian", "basket")
# Sudah termasuk mahal untuk halaman pertama. Angka ini bukan selera: di
# atasnya, pita yang seharusnya meyakinkan orang justru jadi alasan ia
# menutup halaman sebelum sempat melihatnya.
BATAS_TOTAL_KB = 1400


def test_berkas_klip_dan_posternya_ada():
    kurang = [n for n in KLIP
              if not (VIDEO / f"{n}.mp4").exists() or not (VIDEO / f"{n}.jpg").exists()]
    assert not kurang, f"klip atau posternya hilang: {kurang}"


def test_berat_pita_tetap_wajar():
    total = sum((VIDEO / f"{n}{e}").stat().st_size
                for n in KLIP for e in (".mp4", ".jpg"))
    kb = total // 1024
    assert kb <= BATAS_TOTAL_KB, (
        f"pita klip beranda {kb} KB, lewat batas {BATAS_TOTAL_KB} KB")


def test_beranda_memasang_kelima_klip(klien):
    h = klien.get("/landing").text
    assert 'class="demo-rak"' in h, "pita klip tidak ada di beranda"
    for n in KLIP:
        assert f"/static/video/{n}.mp4" in h, f"klip {n} tidak dipasang"
        assert f"/static/video/{n}.jpg" in h, f"poster {n} tidak dipasang"


def test_berkas_klip_benar_benar_disajikan(klien):
    """Terpasang di HTML tidak sama dengan bisa diambil.

    Berkas yang ada di cakram tapi tak terjangkau rute static tetap
    menghasilkan tile kosong, dan itu persis kegagalan yang tak terlihat
    dari sisi pengembang karena halamannya sendiri tetap 200.
    """
    for n in KLIP:
        for alamat, jenis in ((f"/static/video/{n}.mp4", "video"),
                              (f"/static/video/{n}.jpg", "image")):
            r = klien.get(alamat)
            assert r.status_code == 200, (alamat, r.status_code)
            assert r.headers["content-type"].startswith(jenis), \
                (alamat, r.headers["content-type"])


def test_tiap_klip_punya_keterangan_terbaca(klien):
    """Gambar bergerak tanpa nama cuma hiasan.

    Yang membuat pita ini berarti adalah tiap tile menyebut projek dan
    tugasnya: pembaca jadi tahu ia sedang melihat segmentasi, deteksi, atau
    titik kunci, dari projek mana.
    """
    h = klien.get("/landing").text
    for projek in ("sirsak-general", "coca-cola", "frisian-flag",
                   "basket-object-detection"):
        assert projek in h, f"nama projek {projek} tak tertulis di pita"
    for tugas in ("Segmentasi", "Deteksi"):
        assert tugas in h, f"tugas {tugas} tak tertulis di pita"


def test_atribut_pemutar_utuh(klien):
    h = klien.get("/landing").text
    potong = h.split('class="demo-video"')[1:]
    assert len(potong) == len(KLIP), f"video di pita ada {len(potong)}"
    for i, bagian in enumerate(potong):
        tag = bagian.split(">", 1)[0]
        for atribut in ("muted", "loop", "playsinline", 'preload="none"'):
            assert atribut in tag, f"video ke-{i + 1} kehilangan {atribut}"
        assert "aria-label=" in tag, f"video ke-{i + 1} tanpa aria-label"


def test_pemutarnya_menghormati_permintaan_kurangi_gerak():
    """Lima klip yang berputar sendiri bukan pilihan semua orang.

    Yang menyetel "kurangi gerak" di sistemnya sering melakukannya karena
    gerakan membuatnya pusing atau mual, bukan karena selera. Di keadaan
    itu pita ini harus diam dan menampilkan posternya, dengan satu tombol
    kalau ia memang ingin memutarnya.
    """
    isi = (AKAR / "app" / "templates" / "_publik.html").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in isi, "pemutar klip tak memeriksa kurangi-gerak"
    assert "demo-putar" in isi, "tak ada tombol putar untuk keadaan kurangi-gerak"
