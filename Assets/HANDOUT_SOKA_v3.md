# Handout v3 (To-Do List) untuk `program.py`: Kalibrasi Panjang Task lewat Probe Evaluator

Untuk: agentic AI pengerja repo `TheoAaron/Final-Project-SOKA`. Disiapkan 6 Des 2026.
Konteks: Graded #217 = **79** (Q 78.4, S 98.3, E 75.4, K 70.4). Target pemilik: 90. Jenis algoritma bebas diganti/ditambah.

## 0. Aturan main

- Satu file `program.py`; log hanya ke stderr; jangan membaca `*.oracle.json` DI DALAM solver (boleh untuk analisis offline di skrip terpisah, seperti yang dilakukan handout ini).
- Guard waktu tetap: 0.88 x CPU limit, 0.82 x wall limit. TLE = 0 untuk run itu.
- Semua angka di handout ini dari 1 seed pada mesin lain dengan oracle lokal. **Verifikasi ulang 5 seed sebelum diadopsi**, dan hitung biaya probe (FE, CPU, wall) secara jujur.
- Kode harus bisa dijelaskan mahasiswa di ujian lisan. Perbarui `STRATEGY_CARD.md` dan `EXPLAIN.md`, dengan deklarasi AI yang jujur.

## 1. Hasil graded #217 per instance

| Instance | n | Q | E | K | FE terpakai / budget |
|---|---|---|---|---|---|
| H-G1 | 300 | 82.9 | 75.5 | 68.7 | 1,500 / 1,500 |
| H-G2 | 600 | 76.4 | 74.8 | 62.4 | ~4,570 / 12,000 |
| H-G3 | 1000 | 65.6 | 65.0 | 65.1 | ~4,180 / 20,000 |
| H-R1 | 500 | 80.5 | 70.9 | 67.9 | 2,500 / 2,500 |
| H-R2 | 800 | 75.3 | 73.9 | 79.8 | ~5,350 / 16,000 |
| H-R3 | 1000 | 73.6 | 69.9 | 74.2 | ~3,070 / 5,000 |
| H-S1 | 300 | 83.4 | 79.5 | 76.8 | ~4,790 / 6,000 |
| H-S2 | 600 | 87.3 | 87.2 | 62.4 | ~2,620 / 3,000 |
| H-S3 | 1000 | 80.8 | 81.6 | 76.4 | ~4,360 / 20,000 |

Instance n=1000 (terutama H-G3, Q 65.6) masih terlemah.

## 2. Temuan terpenting: batas skor adalah INFORMASI, bukan algoritma pencarian

**T1. Eksperimen "informasi sempurna".** Pada P-G-N, solver saat ini dijalankan dua kali dengan evaluator yang sama: (a) memakai estimasi biasa -> fitness 1.168, **Q 79.9**; (b) panjang task aktual dimasukkan ke `problem.est_length` (hanya sebagai eksperimen offline) -> fitness 1.111, **Q 95.5**, dan hampir semuanya dicapai oleh fase SA saja (hanya 14 FE yang memperbaiki). Jadi pipeline SA + Moore-Hodgson + FE yang sudah ada **cukup bagus**; yang menahan skor adalah ketidaktahuan panjang task (selisih sekitar 15 poin Q, setara sekitar 9 poin total). Ini juga sejalan dengan temuan v2: surrogate terbaik hasil SA tidak sama dengan jadwal aktual terbaik.

**T2. Panjang task BISA dipelajari dari evaluator lewat probe yang dirancang.** Percobaan v2 (memakai neighbor acak kecil di sekitar solusi bagus) gagal (korelasi 0.28). Sebaliknya, **probe berupa jadwal dengan reassign massal acak** + regresi nonlinear (Gauss-Newton/Levenberg-Marquardt dengan gradien analitik, prior e ~ N(0, 0.35^2)) menghasilkan:

| Instance | Probe (N, perubahan) | Korelasi e_hat vs e_true | RMSE e (prior 0.32-0.35) |
|---|---|---|---|
| P-S-N | N=900, <=30% task diubah | **0.93** | **0.14** |
| P-G-N | N=900, <=60% task diubah | **0.89** | **0.17** |
| P-G-N | N=900, <=30% | 0.69 | 0.35 (di-shrink 0.5: 0.25) |
| P-G-N | N=900, <=10% | 0.54 | 0.45 |
| P-G-N | N=900, 100% | 0.77 | 0.27 |
| P-G-N | N=600, <=60% (belum konvergen) | 0.38-0.47 | 0.51-0.69 |
| P-R-N | N=900, <=60% | 0.17 (GN) / 0.35 (LM) | 0.58-0.87 (**gagal**) |

Di mana e_i = L_aktual / L_estimasi - 1.

**T3. Dampak hilir (SA + FE pada panjang hasil kalibrasi, seed 1, Q):**

| Instance | Estimasi biasa | Kalibrasi (biaya probe belum dihitung) | Biaya dihitung kasar (CPU/wall dipotong ~50%) |
|---|---|---|---|
| P-S-N | 79.8 | **93.6** | **91.9** |
| P-G-N (fit korelasi 0.69, shrink 0.6) | 79.9 | 86.2 | 80.7 |

Artinya potensi besar, tetapi (i) keberhasilan identifikasi bergantung pada rancangan probe/optimasi, (ii) biaya probe nyata, (iii) keluarga Synthetic (P-R-*) belum teratasi. Tugasmu: mengubah ini menjadi komponen produksi yang aman.

## 3. Ide algoritma: "Calibrated-Length Hybrid" (CLH)

Urutan solver menjadi: seed + evaluasi (1-3 FE) -> **PROBE** -> **FIT panjang** -> SA (+ Moore-Hodgson + 2-opt) pada panjang terkalibrasi -> fase evaluator (FE-guided) -> **REFIT berkala** dengan data FE yang terkumpul.

Model: `L_i = est_i * (1 + e_i)`. Untuk jadwal S yang dievaluasi dengan fitness aktual F_a(S) (4 angka signifikan), cari e yang meminimalkan `sum_k (F_a(S_k) - F_model(S_k; L))^2 / sigma_n^2 + sum_i e_i^2 / s^2` dengan `s = 0.35`. `F_model` adalah fitness surrogate yang sudah ada (`ScheduleState`), tetapi dengan `lengths = L`. Catatan: `sigma_n` jangan dipasang sebesar kuantisasi (5e-5); pakai sekitar 1e-3 karena model punya ketidakcocokan (hitung terlambat bersifat diskret).

### Gradien analitik (sudah diverifikasi terhadap finite difference, galat relatif ~1e-8)

Untuk jadwal tertentu dan panjang L, simulasikan antrean seperti `_vm_parts` (urut `(prio, id)`, core terpilih = core dengan waktu bebas terkecil). Lalu untuk task `i` pada VM `v` (mips `mu`, pes `p`, rate `r`) di rantai core `c` pada posisi `j`:

```
dF/dL_i = w_cost * r / (mu * Cn)
        + w_makespan * [c adalah core kritis (selesai paling akhir)] / (mu * Mn)
        + w_sla * (jumlah task terlambat pada posisi >= j di rantai core c) / (mu * n * Mn)
        + w_imbalance * dDI/dL_i
dDI/dL_i = ([v == vm_beban_maks] - [v == vm_beban_min]) / (mu * p * mean_B)  -  DI / (mean_B * m) / (mu * p)
         # B_v = busy_v / pes_v ; mean_B = rata-rata B ; DI = (maks B - min B) / mean_B
```

(Bagian "jumlah terlambat" hanya turunan dari komponen tardiness; komponen hitung-terlambat yang diskret diabaikan di turunan.) Pakai fungsi ini untuk Jacobian `J[k, i] = dF/dL_i(S_k) * est_i`.

## 4. To-do list (kerjakan berurutan, catat hasil di NOTES.md)

### Fase A. Eksperimen offline (di skrip terpisah, boleh memakai `*.oracle.json` untuk MENGUKUR)

- [ ] **A1.** Implementasikan identifikasi di skrip `identify_lab.py`: pembangkit probe, fungsi `F_model` + gradien (bagian 3), dan solver Levenberg-Marquardt (accept/reject step, redaman `mu` adaptif; Gauss-Newton polos TIDAK stabil: pada N=600 menyimpang). Ukur korelasi dan RMSE e_hat vs e_true di 6 public instance (P-G-N/T, P-R-N/T, P-S-N/T).
- [ ] **A2.** Rancang probe: basis `a0` = seed `long` (greedy), `prio = deadline` (urutan EDD tetap), tiap probe mengubah VM sebagian task (fraksi acak antara 0.3 x pfrac dan pfrac) ke VM eligible acak. Titik awal yang sudah diuji: pfrac 0.6 terbaik pada GoCJ, 0.3 cukup pada SDSC. Cari nilai N/n (1.0, 1.5, 2.0), pfrac, `sigma_n`, jumlah iterasi LM yang membuat korelasi >= 0.85 di semua keluarga.
- [ ] **A3.** **Keluarga Synthetic (P-R-*) masih gagal** (korelasi 0.17-0.35, residu rms 0.017 vs 0.0004 di SDSC). Hipotesis yang perlu diuji: (a) lonjakan hitung-terlambat (banyak task terlambat, sekitar 90-150) menjadi derau besar; coba probe yang membuat tardiness jenuh atau bobot per-probe/robust loss (Huber) pada residu; (b) pilihan core pada VM multi-core berubah antar probe; coba probe yang hanya mengubah task di VM single-core; (c) bukan masalah model, tetapi konvergensi: coba lebih banyak iterasi, inisialisasi dari solusi ridge linear. Laporkan temuanmu; **jika tidak terselesaikan, CLH harus otomatis mati untuk instance seperti itu (lihat A5)**.
- [ ] **A4.** Vektorisasi: versi Python loop memakan sekitar 0.7 s per pass per 900 probe (n=600) dan 10-14 iterasi x 2 pass. Instance n=1000 dengan N sekitar 1500 butuh puluhan detik, jadi **terlalu mahal**. Vektorkan dengan numpy (misalnya: urutan antrean tetap karena prio=EDD, hitung `cumsum` per grup VM single-core; loop hanya untuk VM multi-core). Target: total waktu fit <= 25% CPU limit.
- [ ] **A5.** Validasi dan pengaman: sisihkan sekitar 15% probe sebagai validasi. Pilih faktor shrink `beta` (e_final = mean + beta (e - mean), pada uji GoCJ beta optimum sekitar 0.5, pada SDSC sekitar 1.2) dengan meminimalkan galat validasi. **Terima hasil fit hanya jika galat validasi < 0.7 x galat tanpa fit; jika tidak, pakai `est` apa adanya** (fallback aman).
- [ ] **A6.** Ukur dampak hilir DENGAN biaya probe dihitung: jalankan pipeline SA + MH + FE-guided yang ada dengan `lengths=[L_hat]`, kurangi budget FE sebanyak jumlah probe, dan kurangi CPU/wall sebesar waktu fit + latensi probe (emulasi latensi per FE sesuai ukuran: sekitar 9 ms untuk n=600, 15 ms untuk n=1000). Bandingkan Q, E, K terhadap baseline pada 5 seed.

### Fase B. Integrasi ke `program.py`

- [ ] **B1.** Setelah evaluasi seed (EDD/min-min/long/slack/cost + varian MH, sudah ada), bangun N probe (jangan melebihi 30% budget FE; N sekitar 1.5 x n sebagai titik awal; untuk instance dengan FE sedikit seperti tier tight, turunkan secukupnya dan andalkan validasi A5). Kirim dalam batch besar; **ukur latensi nyata di judge** (lihat B3).
- [ ] **B2.** Jalankan fit (A1/A4/A5), buat `lengths = [L_hat]` dan bangun ulang semua `ScheduleState` dengan panjang itu (SA, Moore-Hodgson, fase evaluator). Pastikan skor incremental tetap cocok dengan referensi sendiri (validasi seperti `validate_incremental.py`, tetapi memakai L_hat).
- [ ] **B3.** **Ukur latensi evaluator di judge** (probe lokal v2 hanya mengukur sleep emulasi 15.6 ms dan tidak informatif). Buat Test run khusus (satu atau dua kali) yang mengirim jumlah FE tetap dengan ukuran batch berbeda (1, 16, 64, 256) dan bandingkan kolom Waktu; hasilnya menentukan ukuran batch probe dan jumlah probe yang masuk akal untuk n=1000.
- [ ] **B4.** **Refit online**: setelah SA, dan lalu setiap sekitar 500 FE, tambahkan jadwal-jadwal yang sudah dievaluasi (kandidat dekat optimum; informatif) ke himpunan data, jalankan beberapa iterasi LM dengan warm-start, dan terima hanya bila galat validasi membaik. Kandidat baru berikutnya dibangkitkan pada L_hat terbaru.
- [ ] **B5.** **Jaga E (Efficiency)**: E menilai kualitas best-so-far saat 10/25/50% budget FE terpakai. Probe tidak boleh membuat best-so-far buruk: evaluasi seed terbaik (dan varian MH) SEBELUM probe; urutkan probe agar sebagian probe (basis + perturbasi kecil) juga berfungsi sebagai kandidat; setelah fit, segera evaluasi 8-16 kandidat terbaik hasil SA singkat pada L_hat.
- [ ] **B6.** Kendalikan waktu: total fit + probe tidak boleh membuat SA kekurangan waktu. Gunakan alokasi adaptif (misalnya fit maksimal 25% CPU, SA minimal 35%), dan pertahankan guard 0.88/0.82.

### Fase C. Pengujian dan gating

- [ ] **C1.** Jalankan `run_all.py` 5 seed pada 6 public instance (+ uji skala 1000 task / 64 VM) dengan latensi FE realistis (sekitar 9 ms untuk n=600, 13 ms untuk n=800, 15 ms untuk n=1000), melaporkan Q, S, E, K, FE, CPU, wall, jumlah probe, korelasi e_hat vs e_true (di lokal, boleh untuk diagnosa), dan status fallback A5.
- [ ] **C2.** Ablation: baseline (v2) -> +probe/fit/kalibrasi (A5 aktif) -> +refit online (B4). Adopsi hanya bila median total 5 seed naik >= 1.0 poin dan S tidak turun lebih dari 3 poin.
- [ ] **C3.** Uji kasus gagal: instance P-R-* (jika A3 belum terselesaikan) harus fallback ke `est` tanpa menurunkan skor lebih dari 0.5 poin dibanding baseline.
- [ ] **C4.** Test run di server pada satu instance kecil dan satu besar sebelum Graded; pastikan wall <= 85% limit.

### Fase D. Dokumentasi

- [ ] **D1.** `STRATEGY_CARD.md` dan `EXPLAIN.md`: jelaskan (a) eksperimen informasi sempurna dan kesimpulannya, (b) model panjang task, probe, fungsi tujuan, dan alasan LM + prior + validasi/fallback, (c) turunan gradien (bagian 3), (d) cara fase evaluator memakai L_hat, (e) deklarasi AI yang jujur. Siapkan jawaban untuk pertanyaan lisan seperti: "kenapa probe berupa reassign acak yang besar?", "kenapa perlu shrink dan validasi?", "kapan fit dimatikan?".
- [ ] **D2.** Ringkasan jujur di NOTES.md: tabel per instance, apa yang naik, apa yang tidak, dan batas yang masih ada.

## 5. Ekspektasi yang jujur

Jika identifikasi mencapai korelasi >= 0.9 di semua keluarga dan biaya probe terkendali, potensi Q mendekati 90 dan skor total berada di sekitar 85-88. Skor 90 belum terjamin: tiap pengurangan di P-R-*, di n=1000 (wall-limited), dan di E (karena FE dipakai untuk probe) langsung menurunkannya. Jika A3/A5 menunjukkan identifikasi tidak reliabel pada suatu keluarga, matikan CLH di sana dan laporkan alasannya, jangan memaksakan.

## 6. Yang SUDAH diuji dan tidak perlu diulang

- Menggabungkan beberapa move yang membaik menjadi satu kandidat FE (hasil +0.0003).
- Regresi per-task memakai hanya neighbor satu-move di sekitar solusi bagus (korelasi 0.28 pada 6.000 evaluasi).
- Skenario noise lognormal sebagai objektif default (P5): merugikan di SDSC, lambat.
- Mengurutkan ulang antrean akhir menjadi EDD (memperburuk; Moore-Hodgson sudah menggantikannya).
