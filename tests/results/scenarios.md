# Scenario Results (U01, U02, U04, U05, U06)

Acceptance: |e_abs| <= 0.5 (compact), <= 0.01 (standard).
Actual values are raw decryptions before display rounding.

| ID | Profile | Step | Expected | Actual (decrypted) | e_abs | Status | Note |
| :--- | :--- | :--- | ---: | ---: | ---: | :---: | :--- |
| U01 | compact | Activate Enc(0) | 0 | 1.7513260654183711e-09 | 1.751E-09 | OK |  |
| U01 | compact | CheckBalance | 0 | 1.7513260654183711e-09 | 1.751E-09 | OK |  |
| U04 | compact | Topup 100000 | 100000 | 100000.00000000154 | 1.540E-09 | OK |  |
| U04 | compact | Topup 2500.75 | 102500.75 | 102500.75000000247 | 2.470E-09 | OK |  |
| U04 | compact | Topup 0.5 | 102501.25 | 102501.25000000284 | 2.840E-09 | OK |  |
| U04 | compact | Topup 12345 | 114846.25 | 114846.25000000185 | 1.850E-09 | OK |  |
| U05 | compact | Transact kopi-gayo-250g x2 PROMO10 (tagihan) | 22500.0 | 22500.018136611772 | 1.814E-02 | OK | persentase 10% |
| U05 | compact | Transact kopi-gayo-250g x2 PROMO10 (saldo) | 92346.25 | 92346.23186339006 | 1.814E-02 | OK |  |
| U05 | compact | Transact gula-aren-500g x3 HEMAT5K (tagihan) | 40000 | 40000.03615002865 | 3.615E-02 | OK | potongan tetap 5000 |
| U05 | compact | Transact gula-aren-500g x3 HEMAT5K (saldo) | 52346.25 | 52346.19571336141 | 5.429E-02 | OK |  |
| U05 | compact | Transact kopi-gayo-250g x2 COMBO10-500 (tagihan) | 22000.0 | 22000.01820825178 | 1.821E-02 | OK | kombinasi 10% + 500 |
| U05 | compact | Transact kopi-gayo-250g x2 COMBO10-500 (saldo) | 30346.25 | 30346.177505109634 | 7.249E-02 | OK |  |
| U05 | compact | Transact keripik-singkong-150g x4 - (tagihan) | 30000 | 30000.02419220233 | 2.419E-02 | OK | tanpa diskon |
| U05 | compact | Transact keripik-singkong-150g x4 - (saldo) | 346.25 | 346.1533129073086 | 9.669E-02 | OK |  |
| U05 | compact | GetTransact | 4 rekaman, metadata pulih | 4 rekaman | - | OK | |
| U06 | compact | Transact melebihi saldo (saldo) | -87653.75 | -87653.91741461254 | 1.674E-01 | OK |  |
| U06 | compact | Deteksi saldo negatif di klien | negative = true | true | - | OK | |
| U02 | compact | Restart klien+server, CheckBalance | -87653.75 | -87653.91741461254 | 1.674E-01 | OK |  |
| U02 | compact | Restart, GetTransact | 5 rekaman | 5 rekaman | - | OK | |
| U02 | compact | Impor bundel di direktori baru | -87653.75 | -87653.91741461254 | 1.674E-01 | OK |  |
| U01 | standard | Activate Enc(0) | 0 | -1.3018309054897088e-12 | 1.302E-12 | OK |  |
| U01 | standard | CheckBalance | 0 | -1.3018309054897088e-12 | 1.302E-12 | OK |  |
| U04 | standard | Topup 100000 | 100000 | 100000.0 | 0.000E+00 | OK |  |
| U04 | standard | Topup 2500.75 | 102500.75 | 102500.75 | 0.000E+00 | OK |  |
| U04 | standard | Topup 0.5 | 102501.25 | 102501.25 | 0.000E+00 | OK |  |
| U04 | standard | Topup 12345 | 114846.25 | 114846.25 | 0.000E+00 | OK |  |
| U05 | standard | Transact kopi-gayo-250g x2 PROMO10 (tagihan) | 22500.0 | 22500.00010030386 | 1.003E-04 | OK | persentase 10% |
| U05 | standard | Transact kopi-gayo-250g x2 PROMO10 (saldo) | 92346.25 | 92346.24989969615 | 1.003E-04 | OK |  |
| U05 | standard | Transact gula-aren-500g x3 HEMAT5K (tagihan) | 40000 | 40000.0002001663 | 2.002E-04 | OK | potongan tetap 5000 |
| U05 | standard | Transact gula-aren-500g x3 HEMAT5K (saldo) | 52346.25 | 52346.24969952984 | 3.005E-04 | OK |  |
| U05 | standard | Transact kopi-gayo-250g x2 COMBO10-500 (tagihan) | 22000.0 | 22000.00010031831 | 1.003E-04 | OK | kombinasi 10% + 500 |
| U05 | standard | Transact kopi-gayo-250g x2 COMBO10-500 (saldo) | 30346.25 | 30346.249599211544 | 4.008E-04 | OK |  |
| U05 | standard | Transact keripik-singkong-150g x4 - (tagihan) | 30000 | 30000.000133603837 | 1.336E-04 | OK | tanpa diskon |
| U05 | standard | Transact keripik-singkong-150g x4 - (saldo) | 346.25 | 346.2494656076972 | 5.344E-04 | OK |  |
| U05 | standard | GetTransact | 4 rekaman, metadata pulih | 4 rekaman | - | OK | |
| U06 | standard | Transact melebihi saldo (saldo) | -87653.75 | -87653.7509257727 | 9.258E-04 | OK |  |
| U06 | standard | Deteksi saldo negatif di klien | negative = true | true | - | OK | |
| U02 | standard | Restart klien+server, CheckBalance | -87653.75 | -87653.7509257727 | 9.258E-04 | OK |  |
| U02 | standard | Restart, GetTransact | 5 rekaman | 5 rekaman | - | OK | |
| U02 | standard | Impor bundel di direktori baru | -87653.75 | -87653.7509257727 | 9.258E-04 | OK |  |
