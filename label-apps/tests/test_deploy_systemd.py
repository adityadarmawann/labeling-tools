"""
deploy.sh harus mengenali unit systemd yang memegang prod, apa pun namanya.

KEJADIANNYA 21 DESEMBER 2026. Unit systemd-nya diganti nama dari
higolab.service jadi annotate.service. deploy.sh memeriksa kepemilikan prod
dengan `grep -qi "higolab" /proc/$p/cgroup` -- nama yang dipaku di dalam
skrip. Sesudah pergantian nama pemeriksaan itu selalu menjawab "bukan milik
systemd", jadi deploy mengambil cabang tangan: membunuh prod milik unit, lalu
menyalakan prod sendiri dengan `setsid nohup` DI LUAR systemd.

Akibatnya tak ada yang berteriak, dan itu bagian terburuknya. Prod tetap
melayani, jadi dari layar semuanya tampak beres. Yang terjadi di belakang:
unitnya gagal mengikat port 8142 yang kini dipegang proses yatim, mencoba
lagi tiap 5 detik, dan sudah sampai percobaan ke-269 saat ketahuan. Dev di
8043 ikut tak pernah naik, sebab wrapper-nya mematikan dev tiap kali prod
gagal.

Yang dijaga di sini: nama unitnya dibaca DARI PROSESNYA, bukan ditulis di
dalam skrip. Dengan begitu pergantian nama berikutnya tak bisa memutus
pemeriksaan ini lagi.
"""
from __future__ import annotations

import pathlib
import re
import subprocess

AKAR = pathlib.Path(__file__).resolve().parents[1]
DEPLOY = AKAR / "deploy.sh"


def _tanpa_komentar(teks: str) -> str:
    return "\n".join(b for b in teks.splitlines()
                     if not b.lstrip().startswith("#"))


def test_deploy_sh_sintaksnya_sah():
    r = subprocess.run(["bash", "-n", str(DEPLOY)], capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stderr


def test_nama_unit_dibaca_dari_proses_bukan_dipaku():
    kode = _tanpa_komentar(DEPLOY.read_text(encoding="utf-8"))
    assert "/proc/$p/cgroup" in kode, (
        "deploy.sh tak lagi membaca cgroup prosesnya; kepemilikan systemd "
        "tak bisa ditentukan dengan benar")
    # Tak ada nama unit yang dipaku di perintah systemctl-nya.
    for m in re.finditer(r"systemctl\s+(restart|stop|start)\s+(\S+)", kode):
        arg = m.group(2)
        assert arg.startswith('"$') or arg.startswith("$"), (
            f"nama unit dipaku di deploy.sh: `{m.group(0)}`. Begitu unitnya "
            "diganti nama, perintah ini gagal diam-diam dan deploy menyalakan "
            "prod di luar systemd")


def test_tak_ada_nama_unit_lama_yang_tersisa_di_deploy():
    kode = _tanpa_komentar(DEPLOY.read_text(encoding="utf-8"))
    assert "higolab" not in kode.lower(), \
        "deploy.sh masih menyebut nama unit lama di kode yang dijalankan"


def test_cabang_tangan_tetap_ada_untuk_prod_di_luar_systemd():
    """Prod yang memang dinyalakan dengan tangan tetap harus bisa dideploy.

    Perbaikannya tidak boleh berubah jadi "selalu lewat systemd": di mesin
    pengembang tak ada unitnya sama sekali.
    """
    kode = _tanpa_komentar(DEPLOY.read_text(encoding="utf-8"))
    assert "setsid nohup ./start.sh prod" in kode, \
        "cabang menyalakan prod tanpa systemd hilang"
    assert re.search(r'UNIT=\$\(unit_prod\)', kode), \
        "deploy.sh tak lagi menanyakan unit pemegang prod"
