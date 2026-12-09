# Parameter, serialisasi, SIMD, dan pengujian CKKS

Dokumen ini menjelaskan implementasi serta bahan subbab laporan parameter CKKS dan SIMD.
Konfigurasi dan evaluator SIMD yang sudah tersedia dipertahankan; modul klien,
serialisasi bersama, pengujian batas, dan pengukuran reproduksibel melengkapinya.

## Dasar teori

CKKS mengolah bilangan riil/kompleks secara aproksimasi. Encoding memetakan vektor
ke polinomial dalam ring `Z_Q[X]/(X^N + 1)`, dengan hingga `N/2` slot kompleks.
Masukan riil tugas ini memakai satu nilai per slot. Pengalian dengan skala `Delta`
dan pembulatan saat encoding menyebabkan galat; enkripsi serta evaluasi juga
menambah galat. Karena itu hasil dekripsi harus dibandingkan dengan acuan sebelum
pembulatan tampilan uang.

Keamanan berbasis RLWE bergantung pada kesulitan membedakan relasi polinomial
dengan rahasia dan galat kecil dari sampel acak, untuk pilihan parameter yang
sesuai. `N`, ukuran modulus `Q`, dan distribusi galat harus dipertimbangkan bersama.
Menambah modulus tanpa menaikkan `N` dapat menurunkan keamanan. Label keamanan
dalam JSON bukan bukti keamanan; konstruksi konteks harus tetap melewati
pemeriksaan pustaka.

Perkalian ciphertext menaikkan derajat ekspresi dalam secret key dan mengalikan
skala. Relinearization menggunakan `rk` untuk mengembalikan ciphertext hasil ke
dua polinomial. Rescaling membagi skala dengan salah satu prima modulus sekaligus
menghapus prima tersebut. Rantai terbatas berarti jumlah perkalian beruntun juga
terbatas. Penjumlahan/pengurangan memerlukan level dan skala selaras. NTT bawaan
SEAL mempercepat perkalian polinomial; aplikasi tidak mengimplementasikan NTT
atau bootstrapping sendiri. Strategi skala dan rescaling mengikuti
[contoh CKKS Microsoft SEAL](https://github.com/microsoft/SEAL/blob/main/native/examples/5_ckks_basics.cpp).

## Dua profil parameter

Sumber konfigurasi tunggal: `config/ckks-profiles.json`, dibaca klien dan server.
`CONFIG_DIR` dapat menunjuk direktori konfigurasi lain. Profil menentukan kapasitas
dan skala; kode SIMD tidak menanamkan nilai `N` tertentu.

| Profil | N | Bit modulus chain | Delta | Slot | Depth | Total bit modulus |
| --- | ---: | --- | --- | ---: | ---: | ---: |
| compact | 8192 | 60,40,40,60 | 2^40 | 4096 | 2 | 200 |
| standard | 16384 | 60,50,50,50,50,60 | 2^50 | 8192 | 4 | 320 |

Prima terakhir merupakan special prime untuk key switching. Fresh ciphertext
memiliki masing-masing 3/5 prima data; transaksi menghabiskan dua prima melalui
dua perkalian. `standard` menyisakan lebih banyak level setelah transaksi.
Kedua profil memakai konstruksi default TenSEAL/SEAL tanpa menonaktifkan pemeriksaan
keamanan. Uji `test_seal_security_checks_remain_enabled` mencoba chain 240 bit pada
N=8192 dan mensyaratkan penolakan pustaka, melebihi batas 218 bit tc128.

Nilai `multiplicative_depth = len(chain)-2` adalah kapasitas untuk profil ini,
dengan prima tengah mendekati skala. Rumus tersebut bukan jaminan untuk chain/skala
sembarang. Skala lebih besar memberi ruang presisi pecahan, tetapi menghabiskan
anggaran modulus. Memperbesar `N` menambah kapasitas slot serta biaya komputasi
dan ukuran data. Banyaknya tagihan yang dapat ditangani tidak sama dengan depth:
kuantitas setiap transaksi dienkripsi baru; saldo hanya dikurangi hasil tagihan.

## Kontrak serialisasi

`shared/serialization.py` menjadi implementasi Base64 bersama. `client.crypto`
memetakan kegagalan ke `CryptoError`; `server.ckks` mempertahankan `ApiError`
dengan HTTP 400/`INVALID_BASE64`. Format tetap biner serialisasi asli TenSEAL,
lalu Base64 standar RFC 4648 dalam string JSON. Tidak ada format protobuf buatan
sendiri atau perubahan kontrak endpoint.

Decoder menolak string kosong, karakter non-ASCII, whitespace, padding rusak,
pad bits nonkanonik (contoh `Zh==`), dan hasil lebih dari 48 MiB. Batas panjang
string diperiksa sebelum alokasi hasil decoding. Base64 menambah panjang menjadi
`4 * ceil(binary_bytes / 3)`; itu encoding transport, bukan enkripsi tambahan.

`params.bin`, `secret.key`, `public.key`, dan `relin.key` adalah konteks TenSEAL
dengan subset kunci sesuai namanya. Ukuran berkas mencakup pembungkus parameter,
bukan hanya material kunci mentah. `public_context` berisi parameter, pk, rk,
tanpa sk. Format ciphertext/parameter valid tidak membuktikan asal kunci atau
integritas isi.

## SIMD klien dan evaluator

`client.simd.encrypt_batch` mengemas urutan kuantitas menjadi satu CKKSVector
dan mengembalikan `EncryptedBatch(quantities, item_count, vector_size)`.
Default `vector_size = item_count`. Opsi `pad_to` menambahkan nol di belakang,
dengan syarat `1 <= item_count <= pad_to <= N/2`. Kuantitas harus positif dan
finite. Batch kosong/kelebihan kapasitas ditolak, tanpa truncation atau pemecahan
diam-diam. `decrypt_batch` memeriksa panjang hasil dan mengembalikan slot aktif.

`ShopClient.simd_quote` memvalidasi produk, diskon dan rentang tagihan, mengenkripsi
batch, memanggil endpoint yang tersedia, lalu mendekripsi lokal. Contoh setelah
akun `alice` diaktivasi dan `shop` dibentuk seperti layanan klien biasa:

```python
result = shop.simd_quote("alice", [
    {"product_id": "kopi-gayo-250g", "discount_code_id": "COMBO10-500"},
    {"product_id": "teh-melati-100g", "discount_code_id": None},
], [2, 1], pad_to=4)
# result["bills"] berisi dua nilai, sekitar 22000 dan 8500.
```

Endpoint `POST /simd/quote` menerima `user_id`, `items` (ID produk/kode diskon
terbuka dalam urutan slot), dan `quantities` (satu ciphertext Base64).
Respons memuat `bill` Base64, `item_count`, `slot_count`, `vector_size`.
`server.ckks.evaluate_simd` mengenkripsi vektor harga `p`, faktor `1-d`, dan
potongan `k` dengan pk akun, lalu menghitung `(Enc(p) * Enc(q) * Enc(1-d)) - Enc(k)`.
`auto_relin`, `auto_rescale`, dan `auto_mod_switch` aktif pada konteks evaluator.
Slot padding menggunakan p=0, faktor=1, k=0, sehingga mendekati nol.
Tidak diperlukan rotasi, Galois key, atau penjumlahan lintas slot.

Setiap batch hanya memakai satu akun/kunci/profil. Layanan tidak memperbarui
saldo atau riwayat. Pengujian memeriksa jumlah ciphertext benar-benar satu,
penurunan dua level, dua polinomial hasil, NTT aktif, serta saldo/riwayat tetap.
Overflow server tetap memakai kode `BATCH_TOO_LARGE` sesuai kontrak yang ada.

## U07 dan U09

`tests/ckks_probes.py` berjalan hanya di trusted test environment.

U07 menghitung perkalian beruntun dengan 1.1, acuan `Decimal`, toleransi absolut
1e-3. Setiap tahap mencatat depth, jumlah prima tersisa, chain index, skala,
log2(skala), jumlah polinomial, NTT, hasil mentah, dan galat. Chain index dihitung
sebagai prima data tersisa dikurangi satu. Baris penolakan mencatat keadaan
sebelum operasi gagal. Pada pengukuran ini compact menolak perkalian ke-3 dan
standard ke-5 dengan `scale out of bounds`; sebelumnya hasil sesuai toleransi.
Ini menunjukkan batas leveled CKKS tanpa bootstrapping, bukan jumlah maksimum
transaksi yang hanya memperbarui saldo melalui pengurangan.

U09 membangkitkan akun A dan B berparameter sama. Ciphertext A dikuadratkan dengan
rk A sebagai kontrol, lalu ciphertext asli yang sama dievaluasi terisolasi pada
konteks rk B saja (tanpa pk/sk). Dekripsi tetap memakai sk A. Toleransi ditetapkan
1e-3 terhadap `[1.5625, 4]`. Pada pengukuran ini pustaka menerima evaluasi dengan
rk B tetapi menghasilkan angka yang sangat salah. Penolakan exception bukan
satu-satunya hasil yang sah; jangan menganggap keberhasilan deserialize sebagai
jaminan bahwa kunci cocok.

## Reproduksi dan hasil pengukuran

```bash
uv run pytest -q
uv run python tests/run_ckks_benchmarks.py
```

Runner menegakkan minimal 5 warmup dan 30 iterasi terukur per operasi/profil.
Timer `perf_counter_ns` monotonik. P95 memakai nearest-rank pada posisi
`ceil(0.95*n)` mulai 1. Untuk n=30, posisi ke-29. Input, jumlah iterasi, metode,
dan toleransi sama antarprofil; toleransi tagihan 0.25 untuk compact dan 0.01
untuk standard. Ukuran batch 2 dan 8 menggunakan campuran tanpa diskon,
persentase, tetap, dan kombinasi.

Hasil tersedia di `tests/results/ckks_benchmarks/`:

- `environment.json`: perangkat, OS, runtime, versi TenSEAL.
- `diagnostics.json`: hasil mentah U07/U09 beserta kontrol.
- `micro_raw.csv`: setiap sampel waktu; `summary.md`: median/P95 dan speedup.
- `artifact_sizes.csv`: ukuran biner/Base64 (byte dan KiB) parameter, semua
  kunci, konteks publik, saldo fresh/updated, kuantitas, metadata, tagihan,
  serta gabungan input/output SIMD versus scalar.
- `simd_correctness.csv`: acuan, dekripsi mentah SIMD/scalar, galat dan toleransi.

Keygen mencakup parameter/sk/pk/rk serta ekspor dan pemuatan konteks karena memakai
API produksi. Waktu klien mencakup encode/encrypt atau decrypt/decode yang
digabung TenSEAL. Evaluasi Topup/Transact mencakup serialisasi, enkripsi konstanta,
Add/Sub/Mult serta relin/rescale otomatis, tanpa HTTP/DB. Tidak diklaim sebagai
pengukuran relin dan rescale terpisah.

Perbandingan SIMD/scalar memakai evaluator quote yang sama: satu panggilan vektor
versus 2/8 panggilan satu slot. E2E mencakup crypto klien, HTTP localhost dan
lookup SQLite server terpisah. Kedua mode tidak menulis saldo; dengan demikian
pembanding scalar tidak dibebani operasi transaksi tambahan. Ukuran perbandingan
adalah ciphertext saja, tidak termasuk envelope JSON/HTTP. Proses benchmark
sebaiknya tidak bersamaan dengan test/komputasi berat lainnya.

## Analisis dan batas keamanan

Pada hasil tersimpan, galat maksimum tagihan SIMD compact adalah sekitar 0.03619,
sedangkan standard sekitar 0.00020045, masing-masing di bawah toleransi yang
ditetapkan. Untuk 8 tagihan, median evaluasi batch/scalar adalah 14.594/122.026 ms
(compact) dan 53.313/443.776 ms (standard), sekitar 8.36x/8.32x lebih cepat.
Median E2E 8 tagihan adalah 31.575/256.281 ms dan 114.996/896.224 ms.
Output batch compact 131216 byte biner dibanding total scalar 1049728 byte;
standard sekitar 733453 dibanding 5868176 byte. Ukuran ciphertext terkompresi
dapat berubah sedikit antar-enkripsi karena randomisasi.

Pengukuran ini merupakan satu run lokal dengan operasi diukur berurutan, bukan
eksperimen yang mengunci frekuensi CPU atau mengendalikan seluruh beban OS.
Terlihat variasi waktu antartahap: beberapa operasi awal compact lebih lambat
daripada standard, sementara evaluasi 8 slot menunjukkan kebalikannya. Oleh
sebab itu tabel tidak cukup untuk menyimpulkan pengaruh kausal parameter pada
seluruh latensi; angka mentah tetap disertakan, tanpa menyesuaikan hasil agar
sesuai dugaan teori.

Kenaikan N dan panjang chain pada standard diharapkan meningkatkan waktu dan ukuran,
sementara skala 2^50 mengurangi galat untuk masukan uji. Besarnya efek harus dibaca
dari hasil mesin ini, bukan dianggap universal. SIMD membagi biaya operasi
polinomial pada banyak slot: satu ciphertext dapat memuat 2/8 tagihan tanpa
mengirim 2/8 ciphertext berbeda. Bandingkan median dan P95 serta jumlah byte,
karena percepatan jaringan dapat berbeda dari percepatan evaluator.

CKKS menjaga kerahasiaan dengan asumsi RLWE dan penggunaan parameter yang tepat;
tidak menyediakan autentikasi ciphertext. Server tetap melihat akun, produk,
kode diskon, jumlah elemen, ukuran pesan, dan waktu akses. Kebocoran sk memungkinkan
dekripsi ciphertext akun, termasuk riwayat yang tersedia. Konteks publik yang
tidak sengaja menyertakan sk merusak batas kepercayaan. Menurunkan keamanan untuk
mengakomodasi chain lebih panjang bukan solusi.

Aproksimasi bukan aritmetika uang eksak. Nilai besar dapat melampaui representasi
modulus; galat harus dicatat sebelum pembulatan. Saldo negatif dideteksi setelah
dekripsi klien, karena server tidak mengetahui nilainya. Hasil yang terlihat
masuk akal tidak otomatis autentik; replay/rollback dan pembuktian evaluasi
memerlukan mekanisme tambahan di luar CKKS. U09 merupakan demonstrasi kegagalan
semantik akibat rk salah, bukan autentikasi kunci untuk server.
