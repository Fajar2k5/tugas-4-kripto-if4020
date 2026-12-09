# Tugas 4 IF4020 — Toko Daring Berbasis FHE CKKS

Aplikasi toko daring sederhana yang menjaga kerahasiaan saldo, nominal top up, kuantitas pembelian, dan total tagihan menggunakan skema *Fully Homomorphic Encryption* Cheon–Kim–Kim–Song (CKKS). Pengguna dapat mengaktifkan akun, memeriksa saldo, mengisi saldo, membeli barang, dan melihat riwayat transaksi melalui GUI web.

Seluruh pembangkitan kunci, *encoding*, enkripsi, dekripsi, dan *decoding* berlangsung di perangkat pengguna. Server hanya menerima parameter publik, kunci publik (`pk`), dan kunci *relinearization* (`rk`), lalu menghitung tagihan serta memperbarui saldo langsung pada ciphertext tanpa pernah memegang kunci rahasia (`sk`).

## Arsitektur

```
 Peramban (GUI web)
        |  HTTP lokal, nilai plaintext hanya di dalam perangkat
        v
 Local client service  :8001        client/      (trusted)
   - keygen sk/pk/rk, encrypt, decrypt
   - penyimpanan kunci lokal  client_data/<user_id>/
        |
        |  HTTP REST + JSON, objek kriptografi sebagai Base64   <-- trust boundary
        v
 Store server  :8000                server/      (honest-but-curious)
   - CKKS evaluator (Topup, Transact, SIMD)
   - SQLite: artefak publik per akun, ciphertext saldo & riwayat
```

Klien dan server berjalan sebagai dua proses terpisah. Karena TenSEAL tidak berjalan di peramban, GUI memanggil *local client service* (FastAPI, hanya mendengarkan `127.0.0.1`) yang melakukan seluruh operasi kriptografi sisi klien.

## Tech Stack & Dependensi

| Komponen | Pilihan | Versi Teruji |
| :--- | :--- | :--- |
| Runtime | Python (dikelola `uv`) | 3.11 (`>=3.10,<3.13`) |
| Pustaka CKKS | [TenSEAL](https://github.com/OpenMined/TenSEAL) (Microsoft SEAL, NTT bawaan) | `0.3.18` |
| Server & local client service | [FastAPI](https://fastapi.tiangolo.com/) + Uvicorn + Pydantic | `0.165.2` |
| HTTP client (klien ke server) | [httpx](https://www.python-httpx.org/) | `0.29.0` |
| Unggah berkas kunci | python-multipart | `0.0.34` |
| GUI | HTML + CSS + JavaScript tanpa *framework* | - |
| Penyimpanan server | Python stdlib `sqlite3` (WAL) | built-in |
| Pengujian | `pytest` | `9.2.0` |

Dokumentasi TenSEAL: <https://github.com/OpenMined/TenSEAL/tree/main/tutorials>. Semua versi terkunci di `uv.lock`.

## Menjalankan Aplikasi

```bash
uv sync                                                   # pasang dependensi

# Terminal 1: server toko
uv run uvicorn server.main:app --port 8000

# Terminal 2: klien lokal + GUI web
uv run uvicorn client.app:app --port 8001
```

Buka GUI di <http://127.0.0.1:8001>.

| Variabel lingkungan | Proses | Default | Keterangan |
| :--- | :--- | :--- | :--- |
| `DB_PATH` | server | `./data/shop.db` | Berkas SQLite |
| `CONFIG_DIR` | server, klien | `./config` | Lokasi profil CKKS, katalog, dan pemetaan ID |
| `SERVER_URL` | klien | `http://127.0.0.1:8000` | Alamat server toko |
| `CLIENT_DATA_DIR` | klien | `./client_data` | Penyimpanan kunci lokal (di-*ignore* oleh git) |

## Tata Cara Penggunaan GUI

1. **Aktivasi akun.** Isi *ID pengguna*, pilih profil CKKS, lalu klik *Bangkitkan kunci & aktivasi*. Klien membangkitkan `sk`, `pk`, `rk`, mengenkripsi saldo awal 0, dan memanggil `POST /activate`. Kunci baru disimpan secara lokal hanya jika aktivasi berhasil.
2. **Cek saldo.** Tab *Cek Saldo* mengambil ciphertext saldo dari server dan menampilkannya berdampingan dengan hasil dekripsi (nilai tampilan dibulatkan 2 desimal, nilai mentah ditampilkan di bawahnya).
3. **Top up.** Masukkan nominal (bulat atau desimal). Nominal dienkripsi di klien sebelum dikirim.
4. **Transaksi.** Pilih produk, kuantitas, dan kode diskon. GUI menampilkan estimasi tagihan acuan yang dihitung di klien, lalu ciphertext tagihan dan saldo baru dari server beserta hasil dekripsinya.
5. **Riwayat.** Tab *Riwayat* mendekripsi metadata `[ID produk, kuantitas, ID diskon]` dan tagihan setiap transaksi, lalu mencocokkan ID hasil pemulihan dengan ID terbuka yang dicatat server.
6. **Saldo negatif.** Jika tagihan melebihi saldo, server tetap mengurangi saldo. Klien mendeteksi kondisi ini setelah dekripsi dan menampilkan peringatan merah.
7. **Ekspor/impor kunci.** Panel *Ekspor Kunci* mengunduh bundel `.zip` atau tiap berkas (`params.bin`, `secret.key`, `public.key`, `relin.key`, `account.json`). Panel *Impor Kunci* menerima bundel `.zip` atau keempat berkas kunci satu per satu, memverifikasinya, lalu mendekripsi saldo akun dari server tanpa membangkitkan kunci baru.
8. Setiap hasil menyertakan bagian *JSON permintaan dan respons* yang memperlihatkan muatan yang benar-benar dikirim ke server (Base64 dipotong).

| Transaksi | Riwayat & saldo negatif |
| :---: | :---: |
| ![Transaksi](docs/gui/transact.png) | ![Riwayat](docs/gui/history.png) |

## Profil Parameter CKKS (`config/ckks-profiles.json`)

Konfigurasi parameter dipisahkan dari logika aplikasi dan dibaca oleh server maupun klien. Klien membangkitkan kunci dari berkas konfigurasi lokal, bukan dari parameter yang dikirim server.

| Profil | $N$ | Rantai modulus (bit) | $\Delta$ | Slot | Kedalaman perkalian | Batas aman $\lvert x \rvert$ |
| :--- | ---: | :--- | :---: | ---: | ---: | ---: |
| `compact` | 8192 | `[60, 40, 40, 60]` | $2^{40}$ | 4096 | 2 | 524.288 |
| `standard` | 16384 | `[60, 50, 50, 50, 50, 60]` | $2^{50}$ | 8192 | 4 | $\approx 6{,}5 \times 10^{32}$ |

Kedua profil memenuhi batas keamanan 128-bit (`tc128`) Microsoft SEAL. Pemeriksaan keamanan bawaan pustaka tetap aktif.

**Batas aman nilai.** Setelah dua kali *rescale* pada `Transact`, ciphertext tagihan dan saldo berada pada level dengan sisa modulus $q_\ell$. Nilai $x$ hanya dapat dipulihkan jika $\lvert x \rvert \cdot \Delta < q_\ell / 2$, sehingga batasnya $2^{\log_2 q_\ell - \log_2 \Delta - 1}$. Pada `compact`, $q_\ell$ tinggal prima 60 bit sehingga batasnya $2^{19} = 524.288$; saldo 600.000 yang dikurangi tagihan terdekripsi sebagai bilangan acak (*wrap-around*). Klien menolak top up dan transaksi yang melampaui batas ini sebelum mengirim permintaan, dan GUI menampilkan peringatan jika hasil dekripsi berada di luar rentang aman.

## Berkas Kunci & Serialisasi

TenSEAL menyimpan kunci di dalam objek konteks gabungan. Agar setiap kunci dapat diekspor dan diimpor secara terpisah, setiap berkas adalah serialisasi biner bawaan TenSEAL (`Context.serialize`) yang hanya memuat satu jenis kunci.

| Berkas | Isi | Lokasi | Dikirim ke server |
| :--- | :--- | :--- | :---: |
| `params.bin` | Konteks tanpa kunci (N, rantai modulus, skala) | Klien | Tidak (sudah termuat dalam konteks publik) |
| `secret.key` | Konteks + `sk` (izin berkas `0600`) | Klien saja | **Tidak pernah** |
| `public.key` | Konteks + `pk` | Klien | Ya, di dalam `public_context` saat aktivasi |
| `relin.key` | Konteks + `rk` | Klien | Ya, di dalam `public_context` saat aktivasi |
| `account.json` | `user_id`, profil, versi format, versi pustaka, SHA-256 tiap berkas | Klien | Tidak |
| `public_context` | Konteks + `pk` + `rk` (`save_secret_key=False`) | Base64 dalam JSON | Ya, `POST /activate` |
| Ciphertext | `CKKSVector.serialize()` | Base64 dalam JSON dan SQLite | Ya |

- **Versi format:** `format_version = 1`, dimuat dengan TenSEAL `0.3.x` (format protobuf TenSEAL di atas serialisasi Microsoft SEAL). Base64 memakai alfabet standar RFC 4648 dengan *padding*.
- **Enkripsi** memakai konteks dari `public.key`, **dekripsi** memakai konteks dari `secret.key`. Berkas `relin.key` hanya dibutuhkan server.
- **Validasi saat memuat/impor:** setiap berkas harus dapat dimuat dan memuat kunci yang sesuai; parameter keempat berkas harus identik dengan `params.bin` dan dengan salah satu profil; enkripsi uji dengan `pk` harus terdekripsi benar oleh `sk`; perkalian uji memakai `rk` harus menghasilkan kuadrat yang benar; *checksum* SHA-256 pada `account.json` harus cocok. Impor juga memastikan akun aktif di server dengan profil yang sama.

## Pemetaan ID dan Metadata Transaksi (`config/id-map.json`)

Metadata transaksi dienkripsi sebagai vektor `[ID produk, kuantitas, ID diskon]`. ID string dipetakan ke bilangan bulat kecil di klien:

| Produk | ID | Kode diskon | ID |
| :--- | ---: | :--- | ---: |
| `kopi-gayo-250g` | 1 | *(tanpa diskon)* `NONE` | 0 |
| `teh-melati-100g` | 2 | `PROMO10` | 1 |
| `gula-aren-500g` | 3 | `HEMAT5K` | 2 |
| `cokelat-bubuk-200g` | 4 | `COMBO10-500` | 3 |
| `keripik-singkong-150g` | 5 | | |

Hasil dekripsi $\hat{x}$ dipulihkan sebagai $n = \operatorname{round}(\hat{x})$ hanya jika $\lvert \hat{x} - n \rvert \le 0{,}25$ dan $n$ terdaftar di tabel; jika tidak, GUI menandainya *tidak pulih*. Galat CKKS pada metadata yang tidak dikalikan berada di kisaran $10^{-9}$, jauh di bawah toleransi.

## Kontrak REST API Server

Seluruh objek kriptografi berupa string Base64 kanonik dari serialisasi biner TenSEAL. Akun yang belum diaktifkan menghasilkan **`404 ACCOUNT_NOT_FOUND`**. Kesalahan JSON, tipe data, Base64, atau ciphertext menghasilkan **`400`** tanpa mengubah saldo maupun riwayat. Format galat: `{"error": {"code": "...", "message": "..."}}`.

| Metode | Endpoint | Masukan | Keluaran | Status |
| :--- | :--- | :--- | :--- | :---: |
| `POST` | `/activate` | `user_id`, `profile`, `public_context`, `balance` (Enc 0) | `user_id`, `status`, `profile`, `balance` | `201` |
| `GET` | `/check-balance?user_id=` | `user_id` | `user_id`, `profile`, `balance` | `200` |
| `POST` | `/topup` | `user_id`, `amount` (ciphertext) | `user_id`, `balance` | `200` |
| `POST` | `/transact` | `user_id`, `product_id`, `discount_code_id` (opsional), `transaction_id` (opsional), `quantity`, `metadata` (ciphertext) | `transaction_id`, `bill`, `balance`, `created_at` | `201` |
| `GET` | `/get-transact?user_id=` | `user_id` | daftar `transaction_id`, `product_id`, `discount_code_id`, `metadata`, `bill`, `created_at` | `200` |
| `POST` | `/simd/quote` | `user_id`, `items[]`, `quantities` (satu ciphertext vektor) | `item_count`, `slot_count`, `vector_size`, `bill` | `200` |
| `GET` | `/profiles`, `/health` | - | profil CKKS publik, status layanan | `200` |

`Transact` menghitung $t = (p \times q \times (1 - d)) - k$ dengan dua perkalian ciphertext-ciphertext (server mengenkripsi $p$, $1-d$, dan $k$ dengan `pk` akun), lalu `balance' = balance - t`. Pembaruan saldo dan penambahan riwayat disimpan dalam satu transaksi SQLite.

Contoh muatan lengkap ada di [`tests/results/sample_payloads.json`](tests/results/sample_payloads.json).

### API Local Client Service (dipakai GUI)

| Metode | Endpoint | Keterangan |
| :--- | :--- | :--- |
| `GET` | `/api/info` | Status server, profil, katalog |
| `GET` / `POST` | `/api/accounts` | Daftar akun lokal / bangkitkan kunci + aktivasi (`user_id`, `profile`) |
| `POST` | `/api/accounts/import` | *Multipart*: `bundle` (.zip) atau `params`, `secret`, `public`, `relin` (+ `user_id`) |
| `GET` | `/api/accounts/{id}/export` | Unduh bundel `.zip` |
| `GET` | `/api/accounts/{id}/files/{nama}` | Unduh satu berkas kunci |
| `GET` | `/api/accounts/{id}/balance` | CheckBalance + dekripsi |
| `POST` | `/api/accounts/{id}/topup` | `amount` plaintext dari GUI, dienkripsi sebelum dikirim |
| `POST` | `/api/accounts/{id}/transact` | `product_id`, `quantity`, `discount_code_id` |
| `GET` | `/api/accounts/{id}/history` | GetTransact + dekripsi metadata & tagihan |

## Pengujian

```bash
uv run pytest -v                          # seluruh pengujian otomatis (server + klien)
uv run python tests/run_scenarios.py      # tabel masukan/acuan/hasil aktual U01, U02, U04, U05, U06
uv run python tests/run_accuracy.py       # 5 rangkaian transaksi per profil, galat e_abs & e_rel
uv run python tests/run_bench_e2e.py      # latensi end-to-end Topup, Transact, SIMD (5 warm-up + 30 iterasi)
uv run python tests/run_sample_payloads.py  # contoh JSON tiap layanan
```

Skrip skenario, akurasi, *benchmark*, dan contoh muatan menjalankan server sebagai proses `uvicorn` terpisah dan berkomunikasi lewat HTTP sungguhan. Hasil mentah dan ringkasan tersimpan di `tests/results/`.

| ID | Skenario | Pengujian |
| :--- | :--- | :--- |
| U01 | Aktivasi dan saldo awal | `tests/test_client.py::test_u01_activation_with_encrypted_zero_balance` (kedua profil) |
| U02 | Persistensi kunci dan sesi | `test_u02_keys_and_session_survive_client_and_server_restart` (server proses nyata dihentikan dan dijalankan ulang; klien memuat ulang kunci dan mengimpor bundel di direktori baru) |
| U03 | Isolasi antarpengguna | `tests/test_server.py::test_u03_account_isolation_and_5_sequential_transactions_compact` |
| U04 | Topup berulang | `test_u04_repeated_topup_integer_and_decimal` (kedua profil) |
| U05 | Transaksi dan riwayat | `test_u05_discounts_and_history` (diskon persen, potongan tetap, kombinasi, tanpa diskon; kedua profil) |
| U06 | Saldo tidak mencukupi | `test_u06_insufficient_balance_detected_as_negative_on_client` |
| U07 | Batas kedalaman perkalian | `tests/test_ckks_parameters_simd.py`: compact menolak perkalian ke-3, standard ke-5 (`scale out of bounds`); level, scale, dan galat tiap tahap di `tests/results/ckks_benchmarks/diagnostics.json` |
| U08 | Muatan dan ciphertext tidak valid | `tests/test_server.py::test_u08_*` |
| U09 | Kunci evaluasi berbeda | `tests/test_ckks_parameters_simd.py`: rk akun lain diterima pustaka tetapi hasil dekripsi salah; kontrol rk benar sesuai acuan. Hasil mentah di `tests/results/ckks_benchmarks/diagnostics.json` |
| U10 | Akun belum aktif | `tests/test_server.py::test_u10_unactivated_account_returns_404` |

**Batas galat yang ditetapkan sebelum pengujian:** $e_{abs} \le 0{,}5$ rupiah untuk `compact` dan $e_{abs} \le 0{,}01$ rupiah untuk `standard`, dengan $e_{abs} = \lvert y - \hat{y} \rvert$ dan $e_{rel} = e_{abs} / \lvert y \rvert$ untuk $y \ne 0$. Acuan dihitung dengan `decimal.Decimal`, dan galat dicatat dari nilai dekripsi mentah sebelum pembulatan tampilan.

## Dokumentasi API (Bonus)

Spesifikasi OpenAPI 3.1 dan Swagger UI dihasilkan otomatis dari kode FastAPI:
- **Lokal:** `http://127.0.0.1:8000/docs`, `/redoc`, dan `/openapi.json`.
- **Build statis:** `uv run python scripts/export_openapi.py` (menghasilkan `_site/`).
- **Publik:** workflow `.github/workflows/deploy-api-docs.yml` men-deploy ke GitHub Pages pada setiap push ke `main` (<https://fajar2k5.github.io/tugas-4-kripto-if4020/>).

## Struktur Repositori

```
client/
  config.py                 Loader profil, katalog, pemetaan ID, dan tagihan acuan
  crypto.py                 Keygen sk/pk/rk, encrypt/decrypt, validasi berkas kunci
  keystore.py               Penyimpanan kunci lokal, ekspor/impor bundel .zip
  idmap.py                  Pemetaan ID string <-> bilangan bulat dan pemulihan ID
  api.py                    Wrapper HTTP REST ke server
  service.py                Alur Activate/CheckBalance/Topup/Transact/GetTransact sisi klien
  app.py                    Local client service (FastAPI) untuk GUI
  static/                   GUI web (HTML, CSS, JS)
server/
  config.py, db.py, ckks.py, main.py   Server REST API, evaluator CKKS, SQLite
config/
  ckks-profiles.json        2 profil parameter CKKS
  catalog.json              Katalog produk dan aturan diskon
  id-map.json               Pemetaan ID untuk metadata terenkripsi (klien)
scripts/
  export_openapi.py         Ekspor OpenAPI + Swagger UI
tests/
  test_server.py            U03, U08, U10, SIMD, persistensi server
  test_client.py            U01, U02, U04, U05, U06, validasi kunci, local client service
  run_scenarios.py          Hasil aktual skenario U01, U02, U04, U05, U06
  run_accuracy.py           Uji akurasi 5 rangkaian transaksi
  run_bench_e2e.py          Benchmark end-to-end
  run_sample_payloads.py    Contoh JSON ciphertext
  support.py                Helper proses server, persentil nearest-rank
  results/                  Data mentah dan ringkasan hasil
docs/gui/                   Tangkapan layar GUI
```

## Parameter, SIMD, dan Benchmark CKKS

Detail implementasi, dasar teori, kontrak padding, analisis parameter, dan cara
reproduksi tersedia di [dokumen parameter dan SIMD](docs/ckks-parameters-simd.md).
Modul `client/simd.py` menyediakan packing satu ciphertext, padding nol opsional,
penolakan overflow, dan decoding slot aktif. `ShopClient.simd_quote(...)` memakai
endpoint `/simd/quote` yang tersedia tanpa mengubah saldo/riwayat.
Serialisasi Base64 klien dan server memakai `shared/serialization.py`.

```bash
uv run pytest tests/test_ckks_parameters_simd.py -q
uv run python tests/run_ckks_benchmarks.py
```

Runner menggunakan kedua profil dengan 5 warmup dan 30 iterasi, mencatat U07/U09,
micro-benchmark keygen/crypto/evaluator, ukuran artefak, serta perbandingan SIMD
2/8 tagihan dengan evaluasi satu per satu (evaluator dan HTTP end-to-end).
[Ringkasan hasil](tests/results/ckks_benchmarks/summary.md) dan data CSV/JSON di folder yang
sama dapat digunakan untuk kompilasi laporan. Pengukuran tidak menyimpan material
kunci; hanya ukurannya. Jalankan benchmark tanpa proses pengujian berat lain.

## Catatan Keamanan

- `secret.key` tidak pernah disertakan dalam muatan jaringan. Server menolak konteks yang memuat `sk` maupun *field* JSON bernama kunci rahasia.
- Folder `client_data/`, berkas `secret.key`, dan bundel `*-keys.zip` di-*ignore* oleh git. Jangan mengunggah kunci pribadi ke repositori.
- *Local client service* hanya mendengarkan `127.0.0.1` dan tidak memiliki autentikasi; jangan menjalankannya dengan `--host 0.0.0.0`.
- CKKS menjaga kerahasiaan, bukan integritas: server dapat mengubah atau mengganti ciphertext tanpa terdeteksi otomatis oleh klien.
