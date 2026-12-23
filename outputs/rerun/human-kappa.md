# Human agreement: coder-A vs coder-B

labeled: coder-A 100, coder-B 100, both 100

| n | observed agreement | Cohen kappa | PABAK |
|---|---|---|---|
| 100 | 0.680 | 0.525 | 0.360 |

| label | coder-A | coder-B | one-vs-rest kappa |
|---|---|---|---|
| False Positive Suppression | 13 | 10 | 0.559 |
| Malware Evolution | 51 | 51 | 0.680 |
| Optimization | 14 | 17 | 0.428 |
| Refactoring | 8 | 3 | -0.046 |
| Unknown | 14 | 19 | 0.530 |

Confusion (rows coder-A, columns coder-B)

| | False Positive Suppression | Malware Evolution | Optimization | Refactoring | Unknown |
|---|---|---|---|---|---|
| False Positive Suppression | 7 | 1 | 3 | 0 | 2 |
| Malware Evolution | 2 | 43 | 4 | 1 | 1 |
| Optimization | 0 | 5 | 8 | 1 | 0 |
| Refactoring | 1 | 1 | 0 | 0 | 6 |
| Unknown | 0 | 1 | 2 | 1 | 10 |

Disagreements (32)

| commit | coder-A | coder-B |
|---|---|---|
| 0d301454347df2143978a1b040fe6b84e9d92e20 | Refactoring | Unknown |
| 103aae9d4b1d7774073376c1e405c2d39b209fec | Refactoring | Unknown |
| 1ed4b2ee43d320ce7b8ed15a77460956bcbfea50 | Optimization | Malware Evolution |
| 2008f786abfafc10a3eaec6a466835823a9c92ae | Optimization | Malware Evolution |
| 23033cc7e2269cc0da1b2ae7beebca9ac2cde5fb | False Positive Suppression | Optimization |
| 28ed81a8ca1bb7fa5e90addaa3f0251fc6d006d5 | Refactoring | False Positive Suppression |
| 38b1a8694282fff0740b9ab274b12776b0ae53a2 | Malware Evolution | Optimization |
| 38fd7b9a02a2a27fa2c58a441a81bc494f7220d8 | False Positive Suppression | Optimization |
| 4349f58d37c23e931f8b609336beed40ebbe0e42 | False Positive Suppression | Unknown |
| 467e10ca36172299fa241402bda48ef89537da12 | Refactoring | Malware Evolution |
| 507a836c42502149b506837518b79b4c6f286886 | Refactoring | Unknown |
| 52dd7fff6aa9f3d87362c8303b2e062bb1a744c0 | Optimization | Malware Evolution |
| 59904ad918c23bc7f081077234a05ee2e9d97b86 | Malware Evolution | Refactoring |
| 72337779144eea066e5fc471a67cbefe89c0bd4e | Refactoring | Unknown |
| 808417159a173d99420bef9c17edeaa5da8016b4 | False Positive Suppression | Unknown |
| 8d00904191c2c15304155179e2b977a2f820a33f | Optimization | Malware Evolution |
| 90fabf8b91bf3be6e14ad30fd961c44d7e757546 | Unknown | Optimization |
| 9e7e4d1daca79f364c272fc0e80087177996a208 | Malware Evolution | Optimization |
| b1a5fb6b18505c7340f3d69da13e894157cf887a | False Positive Suppression | Optimization |
| b2c04d5c7c34ca19128aa346b304f0a6893a2524 | False Positive Suppression | Malware Evolution |
| bf93fe559be09e8583cbb13c2de28176a722c73c | Optimization | Malware Evolution |
| d26118570b86e7b0f226028bfdc04fe3753fb258 | Optimization | Refactoring |
| d910faf20ec1438567d92eadd2dfc49ac9e5a8e5 | Unknown | Refactoring |
| d9a87bcc5fa87b8554c4052805cf0ca6f7441235 | Malware Evolution | False Positive Suppression |
| d9c8783f1826350c5454dfdfb6a0118e434bbc09 | Malware Evolution | Optimization |
| dad53b6f8debf813fb52cac57ab5f6d490410706 | Unknown | Optimization |
| e8ec475dbccd557a33b4b0e01e39a33016aa603c | Unknown | Malware Evolution |
| ee8154f75c184126bfadae81576fcee9d2758dd0 | Malware Evolution | Optimization |
| f9974ac9a1b75768898e96ad77ed81c212caf34c | Malware Evolution | False Positive Suppression |
| fa04ecba249053ed20a90c300f953a7c53bd9f97 | Refactoring | Unknown |
| fb0673a9d941ecdce0eee47041de313648d608a6 | Malware Evolution | Unknown |
| fc4885ac4790f5a826c1bb7e50ab5c2da6579bff | Refactoring | Unknown |
