# Handout v4 (To-Do List): Arsitektur "Calibrate - Search - Verify"

Untuk: agentic AI pengerja repo `TheoAaron/Final-Project-SOKA`. Disiapkan 7 Des 2026.
Status: Graded #257 (versi 4) = **79** (Q 79.3, S 99.0, E 76.1, K 69.8), sama dengan versi 3. Target pemilik: 90. Pemilik mengizinkan penggantian 2-Opt dan penambahan algoritma baru; Simulated Annealing boleh dipertahankan.

## 0. Aturan main

- Satu file `program.py`; log ke stderr; solver tidak boleh membaca `*.oracle.json` (hanya skrip lab offline yang boleh, untuk MENGUKUR).
- Guard waktu tetap 0.88 x CPU limit dan 0.82 x wall limit.
- Semua angka di handout ini dari 1 seed, mesin lain, oracle lokal. **Verifikasi ulang 5 seed**, dengan biaya probe (FE, CPU, wall) dihitung jujur, sebelum mengadopsi.
- Kode harus bisa dijelaskan mahasiswa di ujian lisan; perbarui `STRATEGY_CARD.md` dan `EXPLAIN.md` dan deklarasi AI yang jujur.

## 1. Kenapa skor tidak berubah

Submission #257 menjalankan konfigurasi default R1: `use_clh=False`, `online_refit=False`. Kalibrasi panjang task (CLH) ditolak oleh gerbang lokal karena kenaikan +0.69/+0.85 poin berada di bawah ambang +1.0. Sebabnya: kalibrasi **dimatikan** di 3 dari 6 public instance (P-R-N dan P-R-T lewat "unsupported-family fallback", P-G-T lewat "size gate"). Di instance tempat kalibrasi aktif, hasilnya jelas positif: P-S-N 87.9 vs 85.3, P-S-T 92.7 vs 90.8, P-G-N 80.8 vs 79.7 (CLH vs R1 lokal). Jadi persoalannya bukan ide kalibrasi, melainkan cakupan dan efisiensinya.

Hasil graded #257 per instance:

| Instance | n | Q | E | K | FE terpakai / budget |
|---|---|---|---|---|---|
| H-G1 | 300 | 79.4 | 71.5 | 68.0 | 1,500 / 1,500 |
| H-G2 | 600 | 78.2 | 76.6 | 58.0 | ~4,300 / 12,000 |
| H-G3 | 1000 | 65.9 | 66.0 | 64.5 | ~4,000 / 20,000 |
| H-R1 | 500 | 86.2 | 75.1 | 67.2 | 2,500 / 2,500 |
| H-R2 | 800 | 78.2 | 76.5 | 80.1 | ~5,250 / 16,000 |
| H-R3 | 1000 | 70.7 | 68.3 | 73.4 | ~2,570 / 5,000 |
| H-S1 | 300 | 82.0 | 78.5 | 79.3 | ~4,100 / 6,000 |
| H-S2 | 600 | 87.3 | 87.0 | 61.9 | ~2,350 / 3,000 |
| H-S3 | 1000 | 85.4 | 85.4 | 76.0 | ~4,140 / 20,000 |

## 2. Bukti baru (diukur, 1 seed, oracle lokal)

**E1. Batas skor adalah informasi, bukan mesin pencarian.** Pada P-G-N, solver yang sama dengan panjang task AKTUAL dimasukkan (hanya di lab): Q **95.0**; dengan estimasi biasa: Q **80.4**. Pada P-S-N: 94.3 vs sekitar 80. Pencarian SA yang ada sudah kuat bila informasinya benar.

**E2. 2-Opt sebenarnya TIDAK tidak efisien.** Pada uji informasi-sempurna yang sama, mematikan `reverse` (2-opt) menurunkan Q: P-G-N 95.0 -> 93.1, P-S-N 94.3 -> 92.1 (sekitar -2 poin). Jadi 2-opt bukan penyebab skor 79. Penggantian 2-opt tetap boleh, tetapi **hanya jika operator pengganti terbukti >= 95.0 / 94.3 pada uji yang sama** (lihat Fase C).

**E3. Identifikasi panjang task BERHASIL di keluarga Synthetic bila probe cukup.** P-R-N (n=800): N=900 probe -> korelasi 0.35 (gagal); **N=1600 probe (2n)** dengan Levenberg-Marquardt 12 iterasi -> korelasi **0.98**, RMSE e **0.069** (prior 0.343), dan masih membaik pada iterasi terakhir. Jadi "unsupported-family fallback" di v3 kemungkinan besar karena probe/iterasi kurang, bukan karena keluarga Synthetic mustahil.

**E4. Cukup mengidentifikasi task-task terbesar (parametrisasi sparse top-K), jauh lebih murah.**

| Instance | Konsentrasi beban kerja | Konfigurasi | Korelasi (task terparameterisasi) | Q estimasi biasa | Q hasil kalibrasi |
|---|---|---|---|---|---|
| P-S-N (n=600) | top 20% task = 94% total beban | top 25% task (150), **N=300 probe** | 0.91 | 79.8 | **93.6** (sama dengan 900 probe penuh) |
| P-G-N (n=600) | top 50% task = 70% beban | top 50% (300), **N=600 probe** | 0.78 (belum konvergen) | 80.4 | **86.5** |

Rumus anggaran: **N = 2K** (K = jumlah task yang diparameterisasi, dipilih dari estimasi terbesar). Ini memotong biaya probe dua sampai tiga kali di SDSC dan memungkinkan kalibrasi di tier "tight" tanpa "size gate".

## 3. Arsitektur baru

Solver menjadi: **Calibrate -> Search -> Verify**. Algoritma yang dipakai:

1. **Sparse Levenberg-Marquardt identification (BARU, inti).** Belajar panjang task aktual dari probe evaluator (nonlinear least squares, prior, validasi, shrink, fallback).
2. **Simulated Annealing tetap sebagai mesin pencarian utama**, tetapi di atas panjang terkalibrasi `L_hat`, dengan operator yang diperbarui: relocate, swap, adjacent, or-opt, **Moore-Hodgson repair** (sudah ada), dan **LNS (Large Neighborhood Search) destroy-and-repair** yang menggantikan segmen-reversal 2-opt bila lolos uji E2.
3. **Posterior-aware candidate screening (BARU, eksperimental).** Memakai ketidakpastian hasil LM untuk memilih kandidat yang dikirim ke FE (bukan di dalam loop SA).

## 4. To-do list

### Fase A. Papan uji (lab offline)

- [ ] **A1. Papan uji informasi-sempurna.** Skrip `lab_perfect.py` yang menjalankan pipeline SA dengan `lengths = panjang aktual` (dari `*.oracle.json`) pada semua public instance, dengan kecepatan dan batas waktu seperti produksi. Rekam Q baseline: P-G-N 95.0, P-S-N 94.3 (dengan 2-opt), 93.1 / 92.1 (tanpa). Ini adalah ukuran KUALITAS PENCARIAN yang bebas derau.
- [ ] **A2. Papan uji identifikasi.** Skrip `lab_identify.py` yang melaporkan, per instance dan konfigurasi: korelasi dan RMSE e_hat vs e_true, residu, jumlah iterasi LM, CPU, dan Q hilir (SA+FE pada L_hat dengan biaya probe DIHITUNG: kurangi budget FE sebanyak probe, dan kurangi CPU/wall sebesar waktu fit dan latensi probe emulasi: sekitar 9 ms/FE untuk n=600, 13 ms untuk n=800, 15 ms untuk n=1000).

### Fase B. Identifikasi sparse (komponen utama)

- [ ] **B1. Pilih K dan N.** `N = min(0.25 x budget_FE, anggaran wall probe / latensi per FE)`; `K = floor(N / 2)`; pilih K task dengan estimasi terbesar. Hapus "size gate" dan "unsupported-family fallback" yang ada: tier tight pun harus bisa dikalibrasi (mis. n=300, budget 1,500 -> N sampai 375, K sampai 187). Parameter task sisa dibiarkan `e = 0` (opsional: satu faktor skala per bucket panjang).
- [ ] **B2. Rancang probe.** Basis: jadwal seed `long`, prioritas tetap `prio = deadline` (EDD), perubahan massal acak: tiap probe mengubah VM sebagian task (fraksi acak antara 0.3 x pfrac dan pfrac; pfrac 0.6 baik di GoCJ/Synthetic, 0.3 cukup di SDSC). **Belum diuji, patut dicoba:** pilih task yang dipindahkan lebih sering dari himpunan top-K (misalnya probabilitas 0.6 untuk top-K, 0.1 untuk lainnya) sehingga tiap FE lebih informatif.
- [ ] **B3. Solver LM.** Parameter `e_i` dengan `L_i = est_i (1 + e_i)`; fungsi tujuan `sum_k (F_a(S_k) - F_model(S_k; L))^2 / sigma_n^2 + sum_i e_i^2 / s^2` dengan `s = 0.35`, `sigma_n` sekitar 1.5e-3 (jangan sekecil kuantisasi 5e-5). Redaman `mu`: mulai 1, kalikan 0.4 bila langkah diterima, 5 bila ditolak; proyeksikan `e` ke [-0.7, 2.5]. **Minimal 12-16 iterasi** (di P-R-N korelasi baru melompat 0.93 -> 0.98 pada iterasi 9 -> 11); hentikan bila penurunan biaya < 1% atau waktu fit habis. Gradien analitik dari handout v3 (diverifikasi vs finite difference) tetap berlaku.
- [ ] **B4. Validasi dan pengaman.** Sisihkan sekitar 15% probe sebagai validasi; pilih faktor shrink `beta` dari galat validasi (terlihat di data: sekitar 0.5 untuk fit lemah, 1.2 untuk fit kuat); terima fit hanya jika galat validasi < 0.7 x galat tanpa-fit, selain itu pakai `est`. Catat `reason` penolakan di log.
- [ ] **B5. Efisiensi.** Model dan gradien harus tervektorisasi (numpy); target fit <= 25% CPU limit. Periksa apakah `scipy` diizinkan oleh soal; jika ya, `scipy.optimize.least_squares` (metode `trf`/`lm`) boleh dipertimbangkan.
- [ ] **B6. Jaga E (Efficiency).** Evaluasi seed terbaik (dan varian Moore-Hodgson) sebelum probe, jalankan probe dalam batch terbesar yang terbukti cepat di judge (lihat E2 di Fase D), dan segera setelah fit evaluasi 8-16 kandidat terbaik hasil SA singkat pada `L_hat` agar best-so-far naik secepatnya.

### Fase C. Mesin pencarian: ganti 2-Opt dengan LNS (jika terbukti)

- [ ] **C1. Implementasikan operator LNS destroy-and-repair di `ScheduleState`** (incremental, hanya antrean VM terdampak):
  - **Destroy** (pilih satu): (a) `k` task terlambat/terburuk menurut surrogate dari 1-2 VM; (b) `k` task acak yang saling terkait (deadline berdekatan atau VM sama); (c) semua task pada satu VM beban tertinggi dikurangi sebagian. `k` sekitar 3 sampai max(5, 0.03 n), diadaptasi.
  - **Repair**: sisipkan ulang task satu per satu dengan **regret-2** (selisih biaya terbaik vs terbaik kedua di antara VM eligible, tentukan dulu yang regret-nya terbesar); posisi dalam antrean ditentukan Moore-Hodgson repair untuk VM terdampak.
  - **Akseptansi**: kriteria Metropolis SA yang sama dengan suhu yang sama.
- [ ] **C2. Gerbang penggantian.** Jalankan papan uji A1 untuk empat susunan operator pada CPU yang sama: (i) baseline dengan 2-opt, (ii) tanpa 2-opt, (iii) LNS + tanpa 2-opt, (iv) LNS + 2-opt. **Ganti 2-opt hanya jika (iii) mencapai Q >= baseline (95.0 / 94.3)** di minimal 4 dari 6 public instance; kalau tidak, pertahankan 2-opt dan LNS sebagai tambahan bila (iv) lebih baik.
- [ ] **C3. Probabilitas operator adaptif.** Sesuaikan peluang tiap operator berdasarkan tingkat keberhasilan teramati (lantai 5%), berdasarkan data papan uji, bukan satu angka tetap.

### Fase D. Integrasi dan ukuran lapangan

- [ ] **D1.** Pipeline produksi: seed + evaluasi -> probe -> fit (B3/B4) -> SA+operator baru pada `L_hat` -> fase evaluator -> refit berkala hanya bila galat validasi membaik.
- [ ] **D2. Ukur latensi evaluator di judge** (probe lokal sebelumnya hanya mengukur sleep emulasi 15.6 ms dan tidak informatif). Buat Test run singkat yang mengirim jumlah FE tetap dengan ukuran batch 1, 16, 64, 256 dan bandingkan kolom Waktu; hasilnya menentukan N maksimum yang masuk wall limit di instance n=1000 (sekitar 15 ms/FE bila biaya per FE; N=1000 sekitar 15 s dari 66 s wall).
- [ ] **D3.** Aktifkan kalibrasi sebagai DEFAULT bila lolos gerbang gabungan: median total 5 seed naik >= 1.0 poin DENGAN SEMUA keluarga/tier diizinkan, S tidak turun lebih dari 3 poin, dan tidak ada instance turun lebih dari 1.5 poin dibanding R1. Bila Synthetic atau tier tertentu tidak lolos, alihkan otomatis ke fallback pada instance tersebut saja.

### Fase E. Eksperimen opsional (hanya bila Fase B-D sudah stabil)

- [ ] **E1. Posterior-aware screening.** Dari LM ambil perkiraan kovarians (diagonal dari `(J^T J / sigma_n^2 + I / s^2)^-1`), buat sekitar 8 sampel panjang, nilai M kandidat teratas SA dengan `rata-rata + kappa x simpangan baku` fitness pada sampel (vektorkan), kirim ke FE kandidat dengan skor risiko terbaik. Jangan dipakai di dalam loop SA (skenario noise di dalam SA terbukti lambat dan merugikan di SDSC pada handout sebelumnya).
- [ ] **E2. Probe aktif.** Setelah probe awal, pilih probe berikutnya yang memperbesar informasi pada task dengan (beban x ketidakpastian posterior) terbesar, supaya N lebih kecil dari 2K. Adopsi hanya jika korelasi pada N yang sama membaik.

### Fase F. Verifikasi dan dokumentasi

- [ ] **F1.** `run_all.py` 5 seed pada 6 public instance + uji skala 1000 task / 64 VM, dengan latensi FE per ukuran. Laporkan Q, S, E, K, FE, CPU, wall, N, K, korelasi (di lab), status fallback, dan best-so-far pada 10/25/50% budget.
- [ ] **F2.** Test run di server sebelum Graded; wall <= 85% limit.
- [ ] **F3.** `STRATEGY_CARD.md` dan `EXPLAIN.md`: jelaskan eksperimen informasi-sempurna (E1), hasil ablation 2-opt (E2) apa adanya, LM sparse (model, probe, gradien, validasi), operator LNS bila diadopsi, dan deklarasi AI yang jujur.

## 5. Ekspektasi yang jujur

- Kenaikan skor di judge bergantung hampir sepenuhnya pada kalibrasi yang aktif di SEMUA keluarga dan tier (Fase B dan D3). Algoritma pencarian baru (Fase C) paling banyak menambah sekitar 2 poin Q di papan uji, dan bisa nol.
- Judge cenderung 4-5 poin lebih rendah dari skor lokal (graded 79 vs lokal 84). Dengan kalibrasi menyeluruh, perkiraan realistis saya: **sekitar 83-87**; **90 belum terjamin**. Tolak klaim berlebihan di dokumentasi.
- Risiko terbesar: biaya probe pada instance n=1000 yang terikat wall-clock, dan penurunan E karena FE awal dipakai untuk probe.

## 6. Sudah diuji dan tidak perlu diulang

- Menggabungkan beberapa move yang membaik menjadi satu kandidat FE.
- Regresi per-task dari neighbor satu-move di sekitar solusi bagus (korelasi 0.28).
- Skenario noise lognormal di dalam loop SA sebagai objektif default.
- Mengurutkan ulang antrean akhir menjadi EDD.
- Hill-climbing murni pada fitness aktual (jenuh; hanya sekitar 0.7% move yang memperbaiki).
