"""
Menggambar mask di atas gambar, lalu menyimpannya sebagai thumbnail.

Thumbnail di-cache per akun. Warna kelas diturunkan dari nama kelasnya, jadi
kelas yang sama selalu berwarna sama tanpa perlu tabel warna.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path

import cv2
import numpy as np

from ..config import get_settings
from .scanner import item_key, kunci_isi

JPEG_QUALITY = 86
# Isi mask di atas gambar. Dinaikkan dari 0.34: pada foto terang (kotak susu
# putih) warna setipis itu nyaris tak terlihat.
OVERLAY_ALPHA = 0.45
# Dinaikkan tiap kali gambar overlay-nya berubah, supaya thumbnail lama yang
# tercache (kunci-nya dari isi berkas, BUKAN dari kode ini) ikut dibuat ulang.
# v3: pose/keypoint digambar seperti Roboflow — rangka tipis berwarna per sisi +
# titik kecil, bbox instance tak dibanjiri warna.
# v4: nomor slot titik dicetak di pratinjau besar (/view), bukan di grid.
# v6: palet kelas kontras-tinggi (menggantikan rona HSL) + warna pilihan projek.
RENDER_VERSI = 6


def hash_kelas(nama) -> int:
    """
    Hash nama kelas yang SAMA PERSIS dengan hashKode di label.js.

    `hash()` bawaan Python tidak bisa dipakai: untuk string ia diacak ulang
    setiap proses (PYTHONHASHSEED), sehingga warna sebuah kelas berubah tiap
    kali server dinyalakan ulang — dan tidak pernah sama dengan warna di kanvas,
    walau komentar di label.js selama ini menyatakan sebaliknya.
    """
    h = 0
    for ch in str(nama):
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    if h >= 0x80000000:            # kembalikan ke rentang bertanda 32-bit
        h -= 0x100000000
    return abs(h)


# Palet kelas: warna-warna yang KONTRASNYA besar dan beda jelas satu sama lain,
# bukan rona-rona HSL yang nyaris serupa seperti rumus lama. Dipilih supaya
# kelas-kelas bersebelahan di daftar tetap mudah dibedakan di kanvas, thumbnail,
# chip grid, dan daftar kelas halaman Versi. Nilai yang SAMA PERSIS dicerminkan
# di PALET pada label.js dan versi.js supaya warna satu kelas identik di mana pun.
PALET = [
    "#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4", "#008080",
    "#f032e6", "#9a6324", "#808000", "#e67e22", "#2980b9", "#c0392b",
    "#16a085", "#8e44ad", "#d35400", "#27ae60", "#2c3e50", "#e84393",
    "#00a8cc", "#f1c40f", "#6ab04c", "#eb4d4b", "#686de0", "#30336b",
]


def _norm_hex(v) -> str | None:
    """'#rrggbb' ternormalkan (huruf kecil, selalu berawalan #), atau None kalau
    bukan hex 6 digit."""
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(v or "").strip())
    return "#" + m.group(1).lower() if m else None


def warna_hex(nama, peta: dict | None = None) -> str:
    """Warna sebuah kelas sebagai '#rrggbb'. UTAMAKAN warna pilihan projek
    (peta[nama]); kalau tak ada, ambil dari PALET berdasar hash nama supaya
    kelas yang sama selalu berwarna sama tanpa perlu menyimpan apa pun."""
    if peta:
        v = _norm_hex(peta.get(nama))
        if v:
            return v
    return PALET[hash_kelas(nama) % len(PALET)]


def warna_kelas(nama, peta: dict | None = None) -> str:
    """Warna kelas sebagai string CSS, sama dengan `warna()` di kanvas."""
    return warna_hex(nama, peta)


def cls_color(key, peta: dict | None = None) -> tuple[int, int, int]:
    """Warna kelas sebagai RGB, untuk menggambar overlay thumbnail."""
    n = int(warna_hex(key, peta)[1:], 16)
    return (n >> 16) & 255, (n >> 8) & 255, n & 255


def _hex_bgr(hx) -> tuple[int, int, int] | None:
    """'#rrggbb' -> (B,G,R) untuk cv2. None kalau bukan hex 6 digit."""
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(hx or "").strip())
    if not m:
        return None
    n = int(m.group(1), 16)
    return (n & 255, (n >> 8) & 255, (n >> 16) & 255)


def _warna_slot(warna: list, idx: int, nama) -> tuple[int, int, int]:
    """Warna BGR satu slot keypoint: UTAMAKAN warna[slot] template (skema sisi
    kiri/kanan/tengah dari impor Roboflow), jatuh ke warna-hash nama kalau tak
    ada. Padanan warnaKp() di label.js supaya thumbnail = kanvas."""
    if 0 <= idx < len(warna):
        c = _hex_bgr(warna[idx])
        if c:
            return c
    return cls_color(nama)[::-1]


def _cari_tugas(img: Path) -> Path | None:
    """.tugas.json projek, ditelusuri ke atas dari gambar. Gambar bisa di akar
    projek, di images/, atau di <split>/images/ — jadi naik beberapa tingkat."""
    d = Path(img).parent
    for _ in range(5):
        p = d / ".tugas.json"
        if p.is_file():
            return p
        if d.parent == d:
            break
        d = d.parent
    return None


def warna_override(item: dict) -> dict:
    """Warna kelas pilihan projek dari .tugas.json: {nama: '#rrggbb'}. {} kalau
    tak ada/ bukan projek berberkas. Dibaca saat menggambar thumbnail supaya
    overlay memakai warna yang sama dengan kanvas & grid."""
    p = _cari_tugas(item["img"])
    if not p:
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    kw = d.get("kelas_warna") if isinstance(d, dict) else None
    if not isinstance(kw, dict):
        return {}
    out = {}
    for k, v in kw.items():
        h = _norm_hex(v)
        if h:
            out[str(k)] = h
    return out


def skeleton_item(item: dict) -> dict | None:
    """Template skeleton projek pose dari .tugas.json: {titik, edge, warna}.

    None kalau bukan projek pose. Nama slot dinormalkan sama seperti
    scanner._skeleton_titik (yang dipakai read_yolo memberi label titik), jadi
    nama di sini pasti cocok dengan label bentuk titiknya. edge/warna diambil
    apa adanya — _sah_skeleton sudah menyelaraskan indeksnya saat menyimpan.
    """
    p = _cari_tugas(item["img"])
    if not p:
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    sk = d.get("skeleton") if isinstance(d, dict) else None
    if not isinstance(sk, dict):
        return None
    titik = [" ".join(str(t or "").split())[:40] for t in (sk.get("titik") or [])]
    if not any(titik):
        return None
    edge = [(int(e[0]), int(e[1])) for e in (sk.get("edge") or [])
            if isinstance(e, (list, tuple)) and len(e) == 2]
    return {"titik": titik, "edge": edge, "warna": list(sk.get("warna") or [])}


def _gambar_pose(im, pose_shapes: list, tpl: dict, sc: float, side: int) -> None:
    """Gambar rangka pose langsung di `im` (opasitas penuh, tajam) ala Roboflow:
    garis sisi tipis berwarna per slot, lalu titik KECIL. Bbox instance SENGAJA
    tidak digambar — Roboflow pun hanya menampilkannya saat kursor di atasnya,
    bukan di grid/pratinjau; membanjirinya warna justru menutupi fotonya."""
    titik, edge, warna = tpl["titik"], tpl["edge"], tpl["warna"]
    # Ukuran relatif thumbnail: kecil, seperti Roboflow. ~2px titik + 1px garis
    # di grid 320; ~4px + 2px di pratinjau 1100.
    r = max(2, round(side / 260))
    lw = max(1, round(side / 550))

    grup: dict = {}
    for s in pose_shapes:
        if s["type"] != "point" or s.get("group_id") is None:
            continue
        x, y = s["pts"][0] * sc
        v = int((s.get("flags") or {}).get("v", 2))
        grup.setdefault(s["group_id"], {})[s["label"]] = (float(x), float(y), v)

    # Sisi dulu, titik menimpanya (sama urutannya dengan label.js:244).
    for byname in grup.values():
        for i, j in edge:
            if not (0 <= i < len(titik) and 0 <= j < len(titik)):
                continue
            a, b = byname.get(titik[i]), byname.get(titik[j])
            if not a or not b or a[2] < 1 or b[2] < 1:   # lewati titik absen
                continue
            col = _warna_slot(warna, i, titik[i])
            cv2.line(im, (round(a[0]), round(a[1])), (round(b[0]), round(b[1])),
                     col, lw, cv2.LINE_AA)

    for byname in grup.values():
        for idx, nm in enumerate(titik):
            p = byname.get(nm)
            if not p or p[2] < 1:                        # absen/dihapus: lewati
                continue
            c = (round(p[0]), round(p[1]))
            col = _warna_slot(warna, idx, nm)
            if p[2] >= 2:                                # visible: titik terisi
                cv2.circle(im, c, r, col, -1, cv2.LINE_AA)
                if r >= 3:                               # tepi tipis agar menonjol
                    cv2.circle(im, c, r, (40, 40, 40), 1, cv2.LINE_AA)
            else:                                        # occluded: cincin kosong
                cv2.circle(im, c, r, col, max(1, lw), cv2.LINE_AA)

    # Nomor slot titik, HANYA di pratinjau besar (side>=700 -> halaman /view
    # "Lihat"), bukan di sel grid yang kecil — di sana lusinan angka cuma jadi
    # bercak. Diletakkan di samping titik, dengan garis luar gelap supaya terbaca
    # di atas latar seterang/segelap apa pun. Diminta supaya titik di layar bisa
    # dicocokkan dengan nomornya.
    if side >= 700:
        fs = max(0.34, side / 2600)
        for byname in grup.values():
            for nm, p in byname.items():
                if p[2] < 1:
                    continue
                org = (round(p[0]) + r + 2, round(p[1]) - r)
                cv2.putText(im, nm, org, cv2.FONT_HERSHEY_SIMPLEX, fs,
                            (0, 0, 0), 3, cv2.LINE_AA)        # garis luar
                cv2.putText(im, nm, org, cv2.FONT_HERSHEY_SIMPLEX, fs,
                            (255, 255, 255), 1, cv2.LINE_AA)  # isi putih


def render(item: dict, side: int):
    """Gambar + mask ter-overlay, diskalakan supaya sisi terpanjang = side."""
    im = cv2.imread(str(item["img"]))
    if im is None:
        return None
    # Diperkecil DULU, baru mask digambar di atasnya. Sebelumnya kebalikannya:
    # garis 3px digambar di gambar 4080px lalu diperkecil ke 320px, jadi lebarnya
    # ikut menyusut ke <0,3px dan lenyap kabur oleh INTER_AREA — itulah kenapa
    # poligonnya "hampir tak kelihatan". Digambar sesudah diperkecil, tebalnya
    # relatif ke ukuran thumbnail dan tetap tajam apa pun resolusi sumbernya.
    h, w = im.shape[:2]
    sc = side / max(h, w)
    ow, oh = max(1, round(w * sc)), max(1, round(h * sc))
    im = cv2.resize(im, (ow, oh), interpolation=cv2.INTER_AREA)
    ov = im.copy()
    # Tebal garis tumbuh pelan dan dibatasi: 2px di ubin grid (~240px), 3px di
    # pratinjau besar /lihat (side≈1100). Rumus lama (/75) membesar lurus sampai
    # ~8px di side 1100 — kotaknya jadi tebal sekali saat gambar dibuka besar.
    tebal = max(2, min(4, round(min(ow, oh) / 180)))

    # Projek pose: titik+bbox instance ditangani terpisah (rangka tajam, titik
    # kecil, tanpa banjir warna). Sisanya (poligon/kotak biasa) seperti dulu.
    tpl = skeleton_item(item)
    # Warna pilihan projek (kalau ada), dibaca sekali per gambar.
    peta = warna_override(item)
    pose_shapes, pakai_overlay = [], False
    for s in item["shapes"]:
        if tpl is not None and s.get("group_id") is not None \
                and s["type"] in ("point", "rectangle"):
            pose_shapes.append(s)
            continue
        col = cls_color(s["label"], peta)[::-1]          # cv2 memakai BGR
        pts = np.round(s["pts"] * sc).astype(np.int32)
        # Titik, garis, dan polyline tidak punya bagian dalam: mengisinya
        # menghasilkan bercak yang tidak ada di anotasinya.
        if s["type"] == "point":
            cv2.circle(im, tuple(pts[0]), max(3, tebal * 2), col, -1, cv2.LINE_AA)
        elif s["type"] in ("line", "linestrip"):
            cv2.polylines(im, [pts], False, col, tebal, cv2.LINE_AA)
        else:
            cv2.fillPoly(ov, [pts], col)
            cv2.polylines(im, [pts], True, col, tebal, cv2.LINE_AA)
            pakai_overlay = True

    out = cv2.addWeighted(ov, OVERLAY_ALPHA, im, 1 - OVERLAY_ALPHA, 0) \
        if pakai_overlay else im
    # Rangka pose digambar SETELAH blend, langsung di hasil akhir: garis & titik
    # keypoint tetap tajam (tidak diredam alpha overlay seperti dulu).
    if tpl is not None and pose_shapes:
        _gambar_pose(out, pose_shapes, tpl, sc, side)
    return out


def _tpl_sepadan(tpl: dict | None, K: int) -> dict:
    """Template skeleton yang indeksnya DIJAMIN sepadan dengan K label versi.

    Template projek bisa saja sudah diubah SESUDAH versinya dibangun. Memakai
    yang sekarang apa adanya akan memberi nama dan warna slot yang salah, dan
    menarik edge antara dua titik yang bukan pasangannya. Kalau panjangnya tak
    cocok, titik tetap digambar tetapi tanpa rangka — lebih baik kurang
    daripada menyesatkan.
    """
    if tpl and len(tpl.get("titik") or []) == K:
        return tpl
    return {"titik": [f"kp{i}" for i in range(K)], "edge": [], "warna": []}


def _tabrak(a, b) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _tag_kelas(im, x: int, y: int, teks: str, col, fs: float,
               dipakai: list | None = None) -> None:
    """Nama kelas sebagai tag berisi warna kelasnya, ditempel di sudut bentuk.

    Bentuk berwarna saja belum menjawab "ini kelas apa" — warna harus dihafal
    dulu, dan pada versi berisi lima kelas itu tidak realistis. Tagnya diberi
    latar PENUH (bukan teks telanjang) supaya terbaca di atas foto seterang
    atau segelap apa pun, dan warna hurufnya mengikuti kecerahan latarnya.
    """
    teks = (teks or "")[:24]
    if not teks:
        return
    tb = max(1, int(round(fs * 2)))
    (tw, th), dasar = cv2.getTextSize(teks, cv2.FONT_HERSHEY_SIMPLEX, fs, tb)
    pad = max(2, int(round(fs * 4)))
    H, W = im.shape[:2]
    # Di atas bentuknya kalau muat; kalau mepet tepi atas, digeser ke dalam.
    ty = y - pad if y - th - 2 * pad >= 0 else y + th + pad
    x0 = min(max(0, x), max(0, W - tw - 2 * pad))
    lebar = tw + 2 * pad
    tinggi = th + pad + dasar

    # Objek berdekatan menaruh tagnya di tempat yang hampir sama, dan dua nama
    # yang bertindih jadi tak terbaca keduanya. Tag yang bentrok digeser turun
    # selangkah demi selangkah; kalau tetap tak dapat tempat, ia TIDAK digambar
    # -- lebih baik satu nama hilang daripada dua nama jadi bubur.
    if dipakai is not None:
        for _ in range(6):
            kotak = (x0, max(0, ty - th - pad), x0 + lebar, ty + dasar)
            if not any(_tabrak(kotak, q) for q in dipakai):
                break
            ty += tinggi + 2
        else:
            return
        if ty + dasar > H:
            return
        dipakai.append((x0, max(0, ty - th - pad), x0 + lebar, ty + dasar))

    y0 = max(0, ty - th - pad)
    y1 = min(H, ty + dasar)
    cv2.rectangle(im, (x0, y0), (min(W, x0 + tw + 2 * pad), y1), col, -1)
    # Huruf gelap di atas warna terang, terang di atas warna gelap (BT.601).
    b, g, r = col
    terang = (0.299 * r + 0.587 * g + 0.114 * b) > 150
    cv2.putText(im, teks, (x0 + pad, ty - max(1, dasar // 2)),
                cv2.FONT_HERSHEY_SIMPLEX, fs,
                (20, 20, 20) if terang else (255, 255, 255), tb, cv2.LINE_AA)


def gambar_versi(p: Path, side: int, bentuk: list[dict], nama_kelas: list[str]):
    """Satu gambar HASIL VERSI dengan anotasinya digambar di atasnya.

    Beda dari render(): sumbernya label YOLO milik versi (ternormalkan, kelas
    berupa indeks), bukan .json ruang kerja — dan gambar hasil versi memang
    sengaja tidak pernah masuk sess.items, jadi tidak bisa lewat jalur
    thumbnail biasa. Konvensi gambarnya dibuat SAMA dengan render() supaya
    pratinjau versi dan grid anotasi terlihat satu bahasa: poligon berisi
    tembus pandang + garis tepi, rangka pose tipis dengan titik kecil.

    Diperkecil DULU baru digambar, sama alasannya seperti di render(): garis
    yang digambar pada gambar 4000px lalu diperkecil akan menyusut jadi tak
    terlihat.
    """
    im = cv2.imread(str(p))
    if im is None:
        return None
    h, w = im.shape[:2]
    f = side / max(h, w)
    if f < 1:
        im = cv2.resize(im, (max(1, int(w * f)), max(1, int(h * f))),
                        interpolation=cv2.INTER_AREA)
    oh, ow = im.shape[:2]
    tebal = max(2, min(4, round(min(ow, oh) / 180)))
    peta = warna_override({"img": p})
    tpl = skeleton_item({"img": p})

    # Skala huruf tag: naik bersama ukuran gambar tapi tak pernah turun di
    # bawah yang masih terbaca di ubin grid.
    fs = max(0.38, min(0.9, side / 900))
    ov = im.copy()
    pakai_overlay = False
    pose_shapes: list = []
    tag: list = []                                     # (x, y, nama, warna)
    K = 0
    for g, b in enumerate(bentuk):
        c = b.get("kelas", 0)
        nama = nama_kelas[c] if 0 <= c < len(nama_kelas) else str(c)
        col = cls_color(nama, peta)[::-1]              # cv2 memakai BGR
        poli = b.get("poli") or []
        pts = np.array([[round(poli[i] * ow), round(poli[i + 1] * oh)]
                        for i in range(0, len(poli) - 1, 2)], dtype=np.int32)
        if b.get("jenis") == "pose":
            # Bbox instance digambar TIPIS dan tanpa isian: pada pose satu
            # objek sering selebar seluruh gambar (lapangan), jadi isian penuh
            # cuma membanjiri fotonya dan menutupi titik-titiknya sendiri.
            if len(pts) >= 3:
                cv2.polylines(im, [pts], True, col, max(1, tebal - 1),
                              cv2.LINE_AA)
                tag.append((int(pts[:, 0].min()), int(pts[:, 1].min()),
                            nama, col))
            kp = b.get("kp") or []
            K = max(K, len(kp))
            for idx, (x, y, v) in enumerate(kp):
                if v < 1:                              # absen: tak ada titiknya
                    continue
                pose_shapes.append({
                    "type": "point", "group_id": g, "_idx": idx,
                    "pts": np.array([[x * ow, y * oh]], dtype=np.float32),
                    "flags": {"v": int(v)}})
            continue
        if len(pts) < 3:
            continue
        cv2.fillPoly(ov, [pts], col)
        cv2.polylines(im, [pts], True, col, tebal, cv2.LINE_AA)
        tag.append((int(pts[:, 0].min()), int(pts[:, 1].min()), nama, col))
        pakai_overlay = True

    out = cv2.addWeighted(ov, OVERLAY_ALPHA, im, 1 - OVERLAY_ALPHA, 0) \
        if pakai_overlay else im
    # Rangka digambar SESUDAH blend supaya garis & titiknya tetap tajam, persis
    # urutan yang dipakai render().
    if pose_shapes:
        t = _tpl_sepadan(tpl, K)
        for s_ in pose_shapes:                         # label menyusul template
            s_["label"] = t["titik"][s_["_idx"]] if s_["_idx"] < len(t["titik"]) \
                else str(s_["_idx"])
        _gambar_pose(out, pose_shapes, t, 1.0, side)
    # Tag digambar PALING AKHIR supaya tidak diredam alpha overlay dan tidak
    # tertimpa rangka pose: namanya harus selalu terbaca utuh.
    dipakai: list = []
    for x, y, nama, col in tag:
        _tag_kelas(out, x, y, nama, col, fs, dipakai)
    return out


# Thumbnail dipakai BERSAMA semua akun, tidak lagi satu salinan per akun.
#
# Pikselnya memang sama untuk siapa pun — ia diturunkan dari gambar, anotasi,
# dan ukurannya saja, tidak ada satu pun bagian yang bergantung pada siapa
# yang melihat. Menghitungnya ulang per akun berarti mengerjakan pekerjaan
# yang sama berkali-kali: terukur 10,89 ms CPU per thumbnail, jadi sepuluh
# orang membuka grid 120 gambar yang sama menghabiskan 13,06 detik-CPU untuk
# hasil yang identik, padahal cukup 1,31.
#
# Ia sekaligus memperbaiki kesalahan yang selama ini tidak kelihatan: dengan
# cache per akun, drop_thumbs_for hanya pernah dipanggil pada sesi orang yang
# MENGEDIT. Kalau A memperbaiki anotasi, salinan milik B tidak pernah
# dibatalkan dan B terus melihat mask yang lama. Kunci yang diturunkan dari
# isi berkasnya membuat itu tidak bisa terjadi lagi — berkasnya berubah,
# kuncinya berubah, dan yang lama tidak pernah terbaca siapa pun.
#
# Berbagi folder tidak membuka akses apa pun: rute /thumb memanggil
# sess.find(path) lebih dulu, jadi orang hanya bisa meminta thumbnail gambar
# yang memang sudah terlihat olehnya. Yang dibagi hasil perhitungannya, bukan
# haknya.
FOLDER_BERSAMA = "_bersama"


def dir_bersama() -> Path:
    d = get_settings().thumb_root / FOLDER_BERSAMA
    d.mkdir(parents=True, exist_ok=True)
    return d


# Sidik template skeleton projek, dimemo per .tugas.json (mtime). Dipakai KUNCI
# cache thumbnail: tanpa ini, mengubah template (mis. menambah `edge` rangka)
# tidak pernah menampilkan garisnya di grid/pratinjau — kunci_isi cuma melihat
# gambar + .json anotasi, BUKAN .tugas.json, jadi frame YOLO (.txt, tanpa .json)
# tetap memakai thumbnail lama tanpa rangka sampai server mati.
_fp_skel: dict = {}


def _skeleton_fp(item: dict) -> str:
    """'' kalau bukan projek pose DAN tak ada warna kelas pilihan; selain itu
    sidik 8-heksa dari (titik, edge, warna) template skeleton DIGABUNG warna
    kelas pilihan projek — berubah tepat ketika yang digambar berubah, termasuk
    saat seseorang menukar warna identitas sebuah kelas."""
    p = _cari_tugas(item["img"])
    if not p:
        return ""
    try:
        mt = p.stat().st_mtime_ns
    except OSError:
        return ""
    c = _fp_skel.get(str(p))
    if c and c[0] == mt:
        return c[1]
    tpl = skeleton_item(item)
    kw = warna_override(item)
    if tpl or kw:
        bahan = json.dumps(
            [tpl["titik"] if tpl else None, tpl["edge"] if tpl else None,
             tpl["warna"] if tpl else None, kw],
            sort_keys=True, ensure_ascii=False)
        fp = hashlib.sha1(bahan.encode()).hexdigest()[:8]
    else:
        fp = ""
    _fp_skel[str(p)] = (mt, fp)
    return fp


def nama_thumb(item: dict, side: int) -> str:
    """`<kunci path>_<kunci isi>_<sisi>[-<sidik>].jpg`.

    Kunci path ditaruh di depan supaya berkas lama sebuah gambar masih bisa
    disapu dengan satu glob saat anotasinya berubah — tanpa itu, tiap suntingan
    meninggalkan thumbnail yatim yang menumpuk selama server hidup. Sidik di
    belakang (rangka + warna kelas pilihan) membuat perubahan keduanya ikut
    membatalkan cache.
    """
    fp = _skeleton_fp(item)
    extra = ("-" + fp) if fp else ""
    return f"{item_key(item)}_{kunci_isi(item)}_{side}v{RENDER_VERSI}{extra}.jpg"


def kunci_cache_thumb(item: dict) -> str:
    """Token pendek yang BERUBAH tepat ketika thumbnail gambar ini berubah.

    Dipakai sebagai `&v=` di URL /thumb supaya URL-nya jadi BERALAMAT-ISI.
    Tanpa ini URL-nya tetap sama selamanya (`/thumb?path=...&s=320`), sehingga
    satu-satunya cara aman adalah menyuruh peramban bertanya ulang tiap kali
    (`no-cache`) -- dan pada grid berisi ratusan gambar itu berarti ratusan
    perjalanan bolak-balik, tiap kali halaman dibuka.

    Dengan kunci ini URL-nya berubah sendiri begitu gambar atau anotasinya
    berubah, jadi yang lama tak akan pernah terpakai lagi dan yang sekarang
    boleh disimpan peramban selama setahun.

    Bahannya sama persis dengan yang menentukan nama berkas thumbnail di
    nama_thumb(): kunci isi (waktu-ubah + ukuran gambar DAN anotasinya), versi
    render, dan sidik skeleton/warna kelas. Sengaja sama, supaya tak mungkin
    ada keadaan di mana berkasnya berganti tetapi URL-nya tidak.
    """
    fp = _skeleton_fp(item)
    return f"{kunci_isi(item)}v{RENDER_VERSI}" + (f"-{fp}" if fp else "")


def thumb_path(sess, item: dict, side: int) -> Path | None:
    """Path thumbnail, dibuat kalau belum ada. Dipakai bersama semua akun."""
    p = dir_bersama() / nama_thumb(item, side)
    if not p.exists():
        im = render(item, side)
        if im is None:
            return None
        # Ditulis ke nama sementara lalu dipindahkan: dua akun bisa meminta
        # thumbnail yang sama pada saat yang sama, dan yang kedua tidak boleh
        # membaca berkas yang baru separuh tertulis. os.replace atomik di
        # dalam satu filesystem.
        # Ekstensi .jpg DIPERTAHANKAN di nama sementara: cv2.imwrite memilih
        # formatnya dari ekstensi, dan ".tmp" membuatnya melempar cv2.error
        # alih-alih menulis apa pun.
        tmp = p.with_name(
            f"{p.stem}.{os.getpid()}.{threading.get_ident()}.tmp.jpg")
        cv2.imwrite(str(tmp), im, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
        try:
            os.replace(tmp, p)
        except OSError:
            tmp.unlink(missing_ok=True)
            return None
    return p
