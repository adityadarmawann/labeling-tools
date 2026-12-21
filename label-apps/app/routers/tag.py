"""
Tag dan nama unggahan untuk gambar di dataset yang sedang dibuka.

Tag itu keterangan yang dipasang ORANG, bukan yang disimpulkan dari isi
gambar: "sesi pagi", "lampu redup", "ulang foto". Gunanya satu — menemukan
kembali sekelompok gambar yang tidak punya ciri lain yang bisa dicari.

Penyimpanannya di app/services/tag.py, satu berkas pendamping per projek.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request

from ..config import Settings, get_settings
from ..deps import current_session_api, bodi_json
from ..services import tag as svc
from ..services import tugas as svc_tugas
from ..log import catat
from ..session import Session
from .. import i18n

router = APIRouter(tags=["tag"])

log = catat("labelapp.tag")

# Satu permintaan menandai sekumpulan gambar sekaligus. Batasnya ada supaya
# satu bodi JSON tidak pernah membuat server menahan daftar tak berhingga di
# memori; 50 ribu sudah jauh di atas dataset terbesar tim ini.
MAKS_SEKALI = 50_000


def _daftar(nilai):
    """
    Daftar tag dari bodi: larik, atau satu tag sebagai string.

    Mengembalikan None kalau bentuknya lain. Diam-diam menganggapnya kosong
    lebih buruk daripada 500 yang digantikannya: permintaannya dijawab
    berhasil, tidak ada tag yang terpasang, dan tidak ada satu pun tanda
    bahwa yang dikirim memang salah bentuk.
    """
    if nilai is None:
        return []
    if isinstance(nilai, str):
        return [nilai]
    if isinstance(nilai, (list, tuple)):
        return [str(x) for x in nilai]
    return None


def _kunci(sess: Session, paths: list[str]) -> list[str]:
    """Path dari peramban -> kunci di berkas tag, hanya yang benar-benar ada.

    Disaring lewat sess.find, bukan dipercaya: tanpa itu rute ini bisa dipakai
    menulis nama berkas apa pun ke dalam berkas tag milik projek orang lain.
    """
    out = []
    for p in paths[:MAKS_SEKALI]:
        it = sess.find(p)
        if it:
            out.append(svc.kunci_gambar(sess.src, it["img"]))
    return out


@router.post("/api/tag/pasang")
async def pasang(request: Request,
                 sess: Session = Depends(current_session_api),
                 settings: Settings = Depends(get_settings)):
    if sess.src is None:
        return {"ok": False, "error": i18n.T("belum ada dataset terbuka")}
    body = await bodi_json(request)
    paths = body.get("paths") or []

    if body.get("tanpa_batch"):
        # Dipakai tepat setelah satu unggahan selesai: yang baru masuk adalah
        # gambar yang belum punya nama batch. Menandainya lewat daftar nama
        # yang dikirim peramban tidak bisa diandalkan, karena isi .zip baru
        # diketahui setelah dibongkar DI SERVER, dan peramban tidak pernah
        # melihat nama berkas di dalamnya.
        #
        # Frame video diekstrak di LATAR: saat /useupload tadi berjalan projek
        # masih 0 frame, jadi sess.items bisa tertinggal di belakang isi disk.
        # Segarkan dari disk dulu (murni-signature, murah kalau tak berubah)
        # supaya frame hasil ekstraksi ikut terhitung -- tanpa ini nama batch
        # dan tag mendarat di NOL gambar untuk unggahan video-saja.
        await asyncio.to_thread(sess.periksa_disk)
        data = await asyncio.to_thread(svc.baca, sess.src)
        kunci = [k for k in (svc.kunci_gambar(sess.src, it["img"])
                             for it in sess.items)
                 if not svc.untuk(data, k)["batch"]]
        if not kunci:
            # TITIK SUNYINYA. Dulu di sini jawabannya "ok, n=0" tanpa satu pun
            # keterangan, dan peramban pun tak memeriksanya: nama batch tampak
            # terpasang saat mengunggah lalu hilang saat halaman dimuat ulang,
            # sebab memang tak pernah tertulis. Penyebab tersering unggahan
            # video, yang frame-nya diekstrak di LATAR sesudah ini berjalan.
            if body.get("batch"):
                log.warning("nama batch %r tidak terpasang: tak ada gambar "
                            "tanpa batch di %s", body.get("batch"), sess.src)
            return {"ok": True, "n": 0, "kosong": bool(body.get("batch")),
                    **svc.hitung(data)}
    else:
        if not isinstance(paths, list) or not paths:
            return {"ok": False, "error": i18n.T("tidak ada gambar yang ditunjuk")}
        kunci = _kunci(sess, [str(p) for p in paths])
    if not kunci:
        return {"ok": False, "error": i18n.T(
            "tidak satu pun gambar itu ada di dataset ini")}

    # Menandai gambar itu MENULIS keterangan tentangnya, jadi ia tunduk pada
    # aturan yang sama dengan menyunting labelnya. Sebelumnya halaman /view
    # menghitung `boleh_tag` untuk menyembunyikan kotaknya, tetapi rutenya
    # sendiri tidak pernah memeriksa — dan aturan yang cuma berlaku di
    # tampilan bukan aturan.
    tdata = svc_tugas.baca_projek(sess.src, settings.uploads_root)
    tambah = _daftar(body.get("tambah"))
    buang = _daftar(body.get("buang"))
    if tambah is None or buang is None:
        return {"ok": False, "error": i18n.T(
            "daftar tag harus berupa larik atau satu teks")}

    # Scope labeler spesifik dicek terhadap batch gambar yang BERLAKU sekarang:
    # labeler yang hanya berhak atas batch tertentu tak bisa memindahkan gambar
    # di luar jatahnya ke dalam/luar scope-nya. Batch dibaca sekali di sini.
    tagcur = await asyncio.to_thread(svc.baca, sess.src)
    tolak = [k for k in kunci
             if not svc_tugas.boleh_labeli(
                 tdata, sess.user, k, svc.untuk(tagcur, k).get("batch", ""))]
    if tolak:
        return {"ok": False, "error": (
            i18n.T(
                "%(a1)s gambar ditugaskan ke orang lain; hanya pelabelnya atau pemilik "
                "projek yang bisa menandainya",
                a1=f'{len(tolak)}'))}

    batch = body.get("batch")
    r = await asyncio.to_thread(
        svc.pasang, sess.src, kunci,
        # String tunggal dibungkus jadi satu unsur. Tanpa ini "abc" dipecah
        # per huruf oleh iterasinya sendiri, dan tiga tag bernama a, b, dan c
        # lahir dari satu tag yang dimaksud.
        tambah=tambah, buang=buang,
        batch=None if batch is None else str(batch))
    data = await asyncio.to_thread(svc.baca, sess.src)
    # `kosong` dibawa ke peramban supaya ia bisa mengatakannya, bukan diam.
    return {"ok": True, "kosong": bool(batch and not kunci),
            **r, **svc.hitung(data)}
