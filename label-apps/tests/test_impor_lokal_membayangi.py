"""
Impor lokal tidak boleh membayangi nama yang dipakai lebih dulu di fungsi yang sama.

KEJADIAN NYATA, 14 Desember 2026
--------------------------------
Penjaga RAM baru menambahkan `from . import gpu_sinyal` DI DALAM `main()`
latih_jalan.py. Python lalu memperlakukan nama itu sebagai variabel LOKAL untuk
seluruh fungsi, termasuk pemakaian puluhan baris di atasnya yang semula
mengandalkan impor tingkat modul. Hasilnya:

    UnboundLocalError: cannot access local variable 'gpu_sinyal'
      latih_jalan.py:112  gpu_sinyal.tandai_latih()

Training lokal mati SEBELUM mulai, dan tidak ada satu pun uji yang
menangkapnya: semua uji di sekitar situ memeriksa sumber sebagai teks, bukan
menjalankan fungsinya.

Pemeriksaan di bawah sengaja SEMPIT. Mengimpor ulang nama modul di dalam fungsi
itu sendiri tidak salah dan dipakai di 16 tempat lain yang baik-baik saja; yang
salah hanya kalau namanya sudah dipakai lebih dulu di fungsi yang sama, sebab
di situlah UnboundLocalError pasti terjadi.
"""
from __future__ import annotations

import ast
import pathlib

AKAR = pathlib.Path(__file__).resolve().parents[1] / "app"


def _nama_impor(simpul: ast.AST) -> list[str]:
    return [(a.asname or a.name).split(".")[0] for a in simpul.names]


def _badan_sendiri(fn: ast.AST):
    """Simpul milik fungsi INI saja; fungsi bersarang punya lingkupnya sendiri."""
    for n in ast.walk(fn):
        if n is not fn and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef,
                                          ast.Lambda)):
            continue
        yield n


def _cacat(path: pathlib.Path) -> list[str]:
    pohon = ast.parse(path.read_text(encoding="utf-8"))
    bersarang = set()
    for fn in ast.walk(pohon):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for n in ast.walk(fn):
                if n is not fn and isinstance(n, (ast.FunctionDef,
                                                  ast.AsyncFunctionDef)):
                    bersarang.add(id(n))

    out = []
    for fn in ast.walk(pohon):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        simpul = list(_badan_sendiri(fn))
        impor_lokal: dict[str, int] = {}
        for n in simpul:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                for nm in _nama_impor(n):
                    impor_lokal.setdefault(nm, n.lineno)
        if not impor_lokal:
            continue
        for n in simpul:
            if not (isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)):
                continue
            baris_impor = impor_lokal.get(n.id)
            if baris_impor is not None and n.lineno < baris_impor:
                try:
                    nama = path.relative_to(AKAR.parent)
                except ValueError:          # berkas contoh di tmp_path
                    nama = path
                out.append(
                    f"{nama}:{n.lineno} fungsi {fn.name}() memakai "
                    f"'{n.id}' sebelum impor lokalnya di baris {baris_impor}")
    return out


def test_tidak_ada_impor_lokal_yang_membayangi_pemakaian_lebih_dulu():
    semua = []
    for f in sorted(AKAR.rglob("*.py")):
        semua += _cacat(f)
    assert not semua, "UnboundLocalError menunggu terjadi:\n  " + "\n  ".join(semua)


def test_pemeriksanya_sendiri_bisa_menangkap_kasus_itu(tmp_path):
    """Alat ukur yang tidak pernah diuji pada contoh buruk tidak bisa
    dipercaya. Ini contoh persis seperti bug 14 Desember."""
    f = tmp_path / "contoh.py"
    f.write_text(
        "from . import gpu_sinyal\n"
        "\n"
        "def main():\n"
        "    gpu_sinyal.tandai_latih()\n"
        "    from . import gpu_sinyal\n"
        "    return gpu_sinyal\n")
    assert _cacat(f), "pemeriksa gagal menangkap kasus yang jelas"


def test_impor_lokal_biasa_tidak_ikut_dituduh(tmp_path):
    """Mengimpor di dalam fungsi itu sah dan dipakai di banyak tempat."""
    f = tmp_path / "contoh.py"
    f.write_text(
        "import json\n"
        "\n"
        "def kerja():\n"
        "    import json\n"
        "    return json.dumps({})\n")
    assert not _cacat(f)
