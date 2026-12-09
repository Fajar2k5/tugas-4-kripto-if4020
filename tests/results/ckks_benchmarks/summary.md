# Pengukuran CKKS dan SIMD

Warmup: 5; iterasi terukur: 30; timer: perf_counter_ns.
P95: nearest-rank, urutkan lalu ambil posisi ceil(0.95*n), indeks mulai 1.

Keygen mencakup parameter/sk/pk/rk, ekspor dan pemuatan konteks klien. Encoding/encryption dan decryption/decoding digabung oleh TenSEAL.
Evaluasi mencakup serialisasi/Base64 dan enkripsi konstanta; tanpa HTTP/DB. Mult menggabungkan relin/rescale otomatis.
E2E SIMD/scalar memakai endpoint quote yang sama: termasuk crypto klien, HTTP localhost, dan pembacaan akun/katalog di SQLite; tidak memperbarui saldo.
Ukuran ciphertext perbandingan tidak mencakup envelope JSON/HTTP. Ukuran key adalah berkas konteks TenSEAL, termasuk parameter pembungkus.
Base64 secret.key hanya dihitung panjangnya secara lokal, tidak dikirim atau disimpan.

Environment: cpu=Intel64 Family 6 Model 183 Stepping 1, GenuineIntel, logical_cores=16, os=Windows 10, python=3.11.12, tenseal=0.3.18

| Profil | Operasi | Median ms | P95 ms |
| --- | --- | ---: | ---: |
| compact | keygen_export_load | 1444.364 | 1916.589 |
| compact | client_encode_encrypt | 25.424 | 29.417 |
| compact | client_decrypt_decode | 5.601 | 7.476 |
| compact | server_topup | 37.655 | 51.658 |
| compact | server_transact | 103.141 | 159.769 |
| compact | simd_2_eval | 68.084 | 119.462 |
| compact | scalar_2_eval | 153.262 | 190.199 |
| compact | simd_8_eval | 14.594 | 16.227 |
| compact | scalar_8_eval | 122.026 | 130.209 |
| compact | simd_2_e2e | 33.091 | 57.823 |
| compact | scalar_2_e2e | 63.030 | 97.405 |
| compact | simd_8_e2e | 31.575 | 37.496 |
| compact | scalar_8_e2e | 256.281 | 309.612 |
| standard | keygen_export_load | 1358.094 | 1435.631 |
| standard | client_encode_encrypt | 11.613 | 13.031 |
| standard | client_decrypt_decode | 5.535 | 6.064 |
| standard | server_topup | 24.622 | 25.672 |
| standard | server_transact | 65.584 | 69.768 |
| standard | simd_2_eval | 57.199 | 76.171 |
| standard | scalar_2_eval | 106.476 | 113.348 |
| standard | simd_8_eval | 53.313 | 86.621 |
| standard | scalar_8_eval | 443.776 | 516.891 |
| standard | simd_2_e2e | 118.018 | 175.110 |
| standard | scalar_2_e2e | 227.792 | 261.169 |
| standard | simd_8_e2e | 114.996 | 157.174 |
| standard | scalar_8_e2e | 896.224 | 966.884 |

| Profil | Tagihan | Speedup eval scalar/SIMD | Speedup E2E scalar/SIMD |
| --- | ---: | ---: | ---: |
| compact | 2 | 2.25 | 1.90 |
| compact | 8 | 8.36 | 8.12 |
| standard | 2 | 1.86 | 1.93 |
| standard | 8 | 8.32 | 7.79 |
