# Accuracy Summary

Reference values use Python `Decimal`; errors are computed on the raw decrypted value before any rounding.

Environment: cpu=11th Gen Intel(R) Core(TM) i3-1115G4 @ 3.00GHz, logical_cores=4, os=Linux 6.18.60-1-lts, python=3.11.18, tenseal=0.3.18

| Profile | Series | Operations | Compared values | max e_abs | mean e_abs | max e_rel |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| compact | 1 | 5 | 8 | 4.914E-02 | 2.080E-02 | 1.045E-06 |
| compact | 2 | 5 | 8 | 9.222E-02 | 5.311E-02 | 2.122E-06 |
| compact | 3 | 6 | 10 | 2.138E-01 | 1.087E-01 | 4.369E-06 |
| compact | 4 | 5 | 8 | 2.684E-01 | 1.633E-01 | 4.405E-06 |
| compact | 5 | 6 | 10 | 3.652E-01 | 2.146E-01 | 1.041E-04 |
| **compact (all)** | - | 27 | 46 | **3.652E-01** | 1.195E-01 | **1.041E-04** |
| standard | 1 | 5 | 8 | 2.716E-04 | 1.149E-04 | 5.779E-09 |
| standard | 2 | 5 | 8 | 5.101E-04 | 2.938E-04 | 1.174E-08 |
| standard | 3 | 6 | 10 | 1.184E-03 | 6.014E-04 | 2.419E-08 |
| standard | 4 | 5 | 8 | 1.486E-03 | 9.045E-04 | 2.439E-08 |
| standard | 5 | 6 | 10 | 2.023E-03 | 1.189E-03 | 5.767E-07 |
| **standard (all)** | - | 27 | 46 | **2.023E-03** | 6.615E-04 | **5.767E-07** |
