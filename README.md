# Tugas 4 IF4020 — CKKS Online Store Server (Porsi Fajar)

Backend HTTP REST API, CKKS Server Evaluator, dan penyimpanan persisten untuk Tugas 4 IF4020 Kriptografi (FHE CKKS). Menggunakan **FastAPI** untuk lapisan HTTP/validasi/OpenAPI otomatis, **TenSEAL** (Microsoft SEAL + NTT bawaan) untuk komputasi homomorfik CKKS, dan **SQLite** (stdlib Python, mode WAL) untuk persistensi atomik.

Server tidak pernah menerima atau menyimpan kunci rahasia (`sk`), menolak konteks privat (`ctx.is_private()`) maupun field `secret_key`, dan tidak pernah mendekripsi ciphertext.

## Tech Stack & Dependensi

| Komponen | Pilihan | Versi Teruji |
| :--- | :--- | :--- |
| Runtime | Python (dikelola `uv`) | 3.11.16 (`>=3.10,<3.13`) |
| Pustaka CKKS | [TenSEAL](https://github.com/OpenMined/TenSEAL) (Microsoft SEAL + NTT) | `0.3.18` |
| Web & API Docs | [FastAPI](https://fastapi.tiangolo.com/) + Uvicorn + Pydantic | `0.165.2` |
| Penyimpanan | Python stdlib `sqlite3` (WAL mode) | built-in |
| Pengujian | `pytest` + `httpx` (`TestClient`) | `9.2.0` |

## Cara Menjalankan

```bash
uv sync                                        # pasang dependensi
uv run uvicorn server.main:app --reload        # http://127.0.0.1:8000
# Dokumentasi interaktif otomatis: http://127.0.0.1:8000/docs (Swagger UI) & /redoc
```

Variabel lingkungan opsional: `DB_PATH` (default `./data/shop.db`), `CONFIG_DIR` (default `./config`).

## Pengujian (U03, U08, U10, SIMD, Persistensi)

```bash
uv run pytest -v
```

Cakupan pengujian di `tests/test_server.py` (8/8 lulus dalam ~3,8 detik):
- **U10:** Panggilan `/check-balance`, `/topup`, `/transact`, `/get-transact` untuk akun belum aktif mengembalikan `404 ACCOUNT_NOT_FOUND`.
- **Validasi Aktivasi:** Menolak konteks yang menyertakan `sk` (`400 SECRET_KEY_FORBIDDEN`), field JSON `secret_key`, profil tidak dikenal, skala/derajat tidak cocok, atau ciphertext rusak.
- **U03 + 5 Transaksi Berurutan (`compact`):** Isolasi dua akun (`alice`, `bob`) dengan kunci berbeda, dekripsi lintas kunci gagal memulihkan saldo, serta 5 transaksi berurutan + top-up desimal berhasil tanpa kehabisan level.
- **Profil Kedua (`standard`):** Aktivasi, top-up, dan 5 transaksi berurutan pada profil `N=16384`.
- **U08 (Format & Manipulasi):** JSON/tipe/Base64/header SEAL rusak, konteks salah, produk/diskon tak dikenal, dan duplikat `transaction_id` ditolak `400`/`409` tanpa mengubah saldo/riwayat; uji terpisah menunjukkan ciphertext valid yang dimanipulasi memakai konteks publik tetap diterima (`200`) dan menghasilkan nilai salah (CKKS tidak menyediakan autentikasi ciphertext).
- **SIMD Bonus (`POST /simd/quote`):** 8 tagihan campuran diskon + padding nol dalam 1 ciphertext; penolakan `400 BATCH_TOO_LARGE` saat melebihi kapasitas slot; tidak mengubah saldo.
- **Persistensi:** Restart aplikasi pada berkas SQLite yang sama tetap mempertahankan saldo dan riwayat.

## Profil CKKS (`config/ckks-profiles.json`)

Konfigurasi parameter dipisahkan dari logika aplikasi:

| Profil | Derajat Polinomial ($N$) | Rantai Modulus (bit) | Skala ($\Delta$) | Slot | Kedalaman Perkalian |
| :--- | ---: | :--- | :---: | ---: | ---: |
| `compact` | 8192 | `[60, 40, 40, 60]` | $2^{40}$ | 4096 | 2 |
| `standard` | 16384 | `[60, 50, 50, 50, 50, 60]` | $2^{50}$ | 8192 | 4 |

Kedua profil memenuhi batas keamanan 128-bit (`tc128`) Microsoft SEAL. Karena `Transact` mengevaluasi tagihan dari `quantity` segar dan memperbarui saldo hanya dengan pengurangan, transaksi berulang tidak menambah kedalaman perkalian pada saldo.

## Kontrak REST API

Seluruh objek kriptografi berupa string Base64 kanonik (RFC 4648) dari serialisasi biner bawaan TenSEAL. Konteks publik diekspor dari klien dengan `ctx.serialize(save_public_key=True, save_secret_key=False, save_galois_keys=False, save_relin_keys=True)`.

| Metode | Endpoint | Deskripsi | Status Sukses |
| :--- | :--- | :--- | :---: |
| `POST` | `/activate` | Registrasi akun (`user_id`, `profile`, `public_context`, `balance` nol) | `201` |
| `GET` | `/check-balance?user_id=` | Ambil ciphertext saldo terkini | `200` |
| `POST` | `/topup` | Penjumlahan homomorfik saldo + `amount` | `200` |
| `POST` | `/transact` | Evaluasi `t = (p × q × (1 − d)) − k`, kurangi saldo & catat riwayat atomik | `201` |
| `GET` | `/get-transact?user_id=` | Ambil daftar riwayat transaksi terenkripsi | `200` |
| `POST` | `/simd/quote` | *(Bonus SIMD)* Evaluasi beberapa tagihan dalam satu ciphertext vektor | `200` |
| `GET` | `/profiles`, `/health` | Daftar profil CKKS publik & status layanan | `200` |

## Dokumentasi API Otomatis (Bonus +3)

Spesifikasi OpenAPI 3.1 dan Swagger UI dihasilkan otomatis langsung dari kode FastAPI (tanpa menulis YAML/HTML secara manual):
- **Lokal:** `http://127.0.0.1:8000/docs`, `/redoc`, dan `/openapi.json`.
- **Build statis lokal:** `uv run python scripts/export_openapi.py` (menghasilkan `_site/index.html` + `_site/openapi.json`).
- **Deploy publik otomatis:** `.github/workflows/deploy-api-docs.yml` otomatis membangun dan men-deploy ke **GitHub Pages** pada setiap push ke `main` (aktifkan *Settings → Pages → Source: GitHub Actions*).

## Struktur Repositori

```
config/
  ckks-profiles.json        Konfigurasi 2 profil parameter CKKS
  catalog.json              Katalog produk & aturan diskon terbuka
server/
  config.py                 Loader & validasi konfigurasi (Pydantic)
  db.py                     Penyimpanan SQLite WAL & transaksi atomik
  ckks.py                   Validator TenSEAL & evaluator Topup/Transact/SIMD
  main.py                   Aplikasi FastAPI & endpoint REST API
scripts/
  export_openapi.py         Ekspor otomatis OpenAPI 3.1 + Swagger UI ke _site/
tests/
  test_server.py            Pengujian U03, U08, U10, 5-tx, SIMD, persistensi
docs/
  LAPORAN_FAJAR.md          Bagian laporan siap copy-paste ke Google Docs
.github/workflows/
  deploy-api-docs.yml       Auto-deploy API Docs ke GitHub Pages
```
