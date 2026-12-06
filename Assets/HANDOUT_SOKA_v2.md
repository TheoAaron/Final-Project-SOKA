# Handout Perbaikan v2 untuk `program.py` (SOKA Hybrid Task Scheduling 2026)

Untuk: agentic AI pengerja repo `TheoAaron/Final-Project-SOKA`. Disiapkan 6 Des 2026.
Konteks: Graded run #163 = **75** (Q 75.6, S 98.2, E 71.5, K 60.8). Target pemilik: 90.

## 0. Aturan main

- Batasan "harus tetap SA + 2-Opt" **sudah dicabut**. Tetap utamakan SA + 2-Opt sebagai kerangka, tetapi boleh menambah/mengganti komponen bila terbukti membantu.
- Satu file `program.py`; log hanya ke stderr; jangan membaca `*.oracle.json` di dalam solver (hanya untuk analisis offline).
- Jangan menaikkan guard waktu (`0.88 x cpu_limit`, `0.82 x time_limit`). TLE = 0 untuk run itu.
- Setiap klaim harus diverifikasi ulang oleh kamu: **semua angka di handout ini berasal dari 1-2 seed, di mesin lain, dengan oracle lokal**. Adopsi perubahan hanya jika median 5 seed membaik (lihat bagian 5).
- Kode harus bisa dijelaskan mahasiswa di ujian lisan. Perbarui `STRATEGY_CARD.md` dan `EXPLAIN.md`, dan deklarasi AI harus jujur.

## 1. Ekspektasi yang jujur

Skor 90 membutuhkan Q rata-rata sekitar 90 (fitness setengah jalan antara anchor GA dan BKS) di semua instance. Q adalah 60% skor dan dibatasi oleh ketidaktahuan panjang task aktual. Perbaikan di bawah realistis menambah beberapa poin; **90 belum tentu tercapai**. Jangan memaksakan klaim itu di dokumentasi. Lapor apa adanya.

## 2. Hasil graded #163 per instance

| Instance | n | Q | E | K | FE terpakai / budget | Wall |
|---|---|---|---|---|---|---|
| H-G1 | 300 | 78.6 | 67.0 | 66.5 | 1,500 / 1,500 | 16.6 s |
| H-G2 | 600 | 74.4 | 72.9 | 64.2 | 4,684 / 12,000 | 41.3 s |
| H-G3 | 1000 | 68.5 | 68.3 | 59.3 | 4,230 / 20,000 | 66.0 s |
| H-R1 | 500 | 78.4 | 68.6 | 61.3 | 2,500 / 2,500 | 32.5 s |
| H-R2 | 800 | 74.7 | 72.0 | 68.0 | 5,359 / 16,000 | 65.9 s |
| H-R3 | 1000 | 70.1 | 64.9 | 53.5 | 3,359 / 5,000 | 61.8 s |
| H-S1 | 300 | 78.6 | 73.1 | 70.5 | 4,966 / 6,000 | 24.8 s |
| H-S2 | 600 | 89.3 | 87.4 | 49.9 | 2,834 / 3,000 | 36.8 s |
| H-S3 | 1000 | 67.9 | 69.0 | 53.7 | 4,300 / 20,000 | 66.0 s |

Pola: instance n=1000 paling lemah (Q 68-70) dan **berhenti karena wall-clock, bukan karena FE habis**. K rendah di semua instance.

## 3. Temuan diagnosis (terukur)

**D1. Fase SA tidak menyumbang apa-apa ke hasil akhir.** Pada P-G-N (seed 1): SA menjalankan 284.009 iterasi (45% CPU). Surrogate terbaik turun dari 1.058 menjadi 1.014, tetapi fitness AKTUAL jadwal itu hanya bergerak dari 1.299 ke 1.274. Snapshot sepanjang lintasan SA (setiap 10% waktu) punya fitness aktual 1.29-1.37. Hasil akhir solver 1.172 **seluruhnya berasal dari fase local search berpandu evaluator** yang mulai dari seed heuristik (aktual 1.299). Jadi 45% CPU dipakai untuk menghasilkan jadwal yang tidak lebih baik dari seed.

**D2. Surrogate sistematis terlalu optimis.** Seed `long` pada P-G-N: estimasi 1.058 vs aktual 1.299. Rinciannya: makespan 0.403 -> 0.498, cost 0.632 -> 0.697, imbalance 0.004 -> 0.059, jumlah task terlambat 37 -> 81. Pada P-S-N: estimasi 1.093 vs aktual 1.625.

**D3. Urutan antrean EDD bukan urutan terbaik untuk metrik SLA.** (a) Pada solusi akhir solver, mengganti urutan antrean menjadi EDD memperburuk: terlambat 46 -> 98, fitness 1.1655 -> 1.1915 (least-slack dan SPT lebih buruk lagi). Artinya operator urutan (2-opt, adjacent, or-opt) memang bernilai. (b) Metrik SLA menghitung JUMLAH task terlambat. Untuk meminimalkan jumlah task terlambat pada satu mesin ada algoritma klasik **Moore-Hodgson**: urut EDD, bila ada yang terlambat buang task terpanjang ke akhir antrean. Diuji pada seed (`long`, `minmin`, `cost`) di enam public instance: mengganti urutan EDD dengan Moore-Hodgson memperbaiki fitness aktual >= 0.005 pada **15 dari 18 kasus**, gain terbesar sekitar 0.10 (P-G-N minmin, P-G-T cost), contoh P-G-N `long`: 1.299 -> 1.244 dengan durasi dikalikan faktor pesimis 1.3. Skala terbaik bervariasi per kasus (1.15-1.5), dan skala 1.8 sering merugikan.

**D4. Hill-climbing satu-move sudah jenuh.** Pada solusi bagus (P-G-N), dari 600 move acak hanya **0.7%** yang memperbaiki fitness aktual (swap 2.8%, relocate 0.3%, reverse/adjacent/or_opt 0%). Menggabungkan beberapa move yang membaik menjadi satu kandidat sudah dicoba: hanya ~4% batch punya >= 2 move yang membaik, hasilnya +0.0003. **Tidak layak.**

**D5. Mengidentifikasi panjang aktual per-task dari hasil FE tidak layak.** Regresi ridge pada 6.000 evaluasi neighbor (gradien analitik sudah diverifikasi) hanya memulihkan koreksi per-task dengan korelasi 0.28 dan tidak memperbaiki prediksi delta pada data uji. Jangan menghabiskan waktu di sini.

**D6. P5/P6 (skenario noise, bobot SLA tambahan) tidak boleh diadopsi global.** P-G-N (2 seed): core 79.0, p6 79.0, p5 80.2, p5+p6 81.5. P-S-N: core 85.2, p5+p6 70.0 (jauh lebih buruk, ~3x lebih lambat per iterasi). Alternatif murah: objektif risiko analitik (makespan = mean + k sigma, SLA = peluang terlambat via Normal CDF; tanpa sampling, kecepatan SA tidak turun). Dengan sigma=0.3, k=1.0: P-G-N 79.0 -> 79.8, P-S-N 85.2 -> 87.5 (K naik 67 -> 73). Dengan sigma=0.4, k=1.5: tidak ada gain (78.9, 84.6). Kesimpulan: gain kecil dan sensitif; perlakukan sebagai opsi yang diuji 5 seed.

**D7. Wall-clock membatasi FE di instance besar.** Wall / FE sekitar 8.8 ms (n=600) dan sekitar 15.6 ms (n=1000), kasarnya naik seiring n. Belum diketahui apakah biaya itu per-FE (ukuran payload) atau per-panggilan `evaluate`. Ini menentukan apakah batch lebih besar menambah jumlah FE secara signifikan.

**D8. K hanya bisa dipengaruhi lewat objektif dan urutan.** `evaluate` hanya mengembalikan fitness, bukan SLA. Fitness sudah memuat 0.3 x SLA, tetapi K (15%) memberi hadiah tambahan untuk pelanggaran yang lebih kecil.

## 4. Rencana perbaikan (urut prioritas)

### R1. Operator antrean Moore-Hodgson dengan faktor pesimis (tambahan untuk keluarga 2-opt)

Tambahkan fungsi berikut, lalu gunakan di dua tempat: (a) setiap seed dibuat ulang dengan urutan Moore-Hodgson, dan (b) sebagai move baru `mh_repair` pada satu VM di SA dan di fase evaluator.

```python
import heapq

def moore_hodgson_order(problem, tasks_on_vm, vm, rho):
    """Urutan antrean satu VM yang meminimalkan jumlah task terlambat (estimasi x rho).
    rho > 1 = pesimis karena estimasi terbukti terlalu optimis (D2)."""
    eff = problem.mips[vm] * problem.pes[vm]          # pendekatan: VM multi-core = 1 mesin lebih cepat
    ordered = sorted(tasks_on_vm, key=lambda t: (problem.deadline[t], t))
    kept, heap, total, late = [], [], 0.0, []
    for t in ordered:
        d = rho * problem.est_length[t] / eff
        kept.append(t); heapq.heappush(heap, (-d, t)); total += d
        if total > problem.deadline[t]:
            neg_d, longest = heapq.heappop(heap)
            total += neg_d                             # neg_d negatif: buang task terpanjang
            kept.remove(longest); late.append(longest)
    return kept + sorted(late, key=lambda t: (problem.deadline[t], t))
```

Pemilihan `rho` dengan FE (murah, sekitar 5 FE): ambil seed terbaik menurut surrogate, bangun varian untuk `rho` in {1.0, 1.15, 1.3, 1.5} plus versi EDD, evaluasi semuanya, pakai `rho` terbaik untuk semua operasi `mh_repair` berikutnya. Seed dengan urutan lebih baik juga menaikkan E (kualitas di checkpoint 10/25/50% FE). Pastikan hasilnya tetap ditulis sebagai `prio` per-VM (rank antrean). Validasi: skor surrogate harus tetap cocok dengan `Problem.surrogate`.

### R2. Alokasi ulang anggaran CPU (D1)

- Batasi SA menjadi sekitar 10-15% dari CPU yang tersisa (bukan 45%). SA bukan lagi "pencari optimum surrogate"; fungsinya menghasilkan kandidat beragam untuk pool awal. Jangan mengirim `best_surrogate` ke FE sebagai harapan utama.
- Sisa CPU dan FE untuk fase evaluator (R4). Pada instance n=1000 yang terikat wall-clock, pemangkasan SA membebaskan waktu untuk lebih banyak FE.
- Lapor di NOTES.md: iterasi SA, FE terpakai, FE yang menghasilkan perbaikan, dan wall yang dipakai.

### R3. Ukur latensi evaluator (D7) sebelum mengubah ukuran batch

Buat `latency_probe.py` (hanya untuk Test run): pada satu instance, untuk B in {1, 16, 64, 256}, kirim 256 jadwal berbeda (neighbor acak dari seed) dalam batch berukuran B, ukur `time.perf_counter()` di sekitar `evaluate`, cetak ms per panggilan dan ms per FE ke stderr. Bila stderr tidak terlihat di halaman hasil, kirim empat Test run terpisah yang masing-masing memakai satu nilai B dengan jumlah FE tetap lalu bandingkan **Waktu** di halaman Submissions. Putusan:
- jika waktu per FE turun jelas pada B besar -> naikkan `batch_size` (sekarang 8-16) sehingga FE per detik naik;
- jika waktu per FE tetap -> biaya per FE (payload), batch tidak membantu; fokus pada kualitas pemilihan kandidat.

Tambahkan ke log akhir solver: total waktu di dalam `evaluate`, jumlah panggilan, CPU di luar `evaluate`.

### R4. Fase evaluator: ILS / SA pada fitness aktual (tetap keluarga SA + 2-Opt)

Karena hill-climbing murni jenuh (D4), ubah fase evaluator menjadi **Iterated Local Search dengan akseptansi Metropolis pada fitness aktual**:

```python
# state: cur (state diterima), f_cur (aktual), best (terbaik sepanjang masa), f_best
# T0 dikalibrasi dari delta AKTUAL yang sudah teramati (median delta positif / 1.2), cooling berbasis FE terpakai
for each batch:
    evaluate neighbors of cur (move: relocate, swap, reverse, adjacent, or_opt, mh_repair)
    n_star = best neighbor by actual
    d = f(n_star) - f_cur
    if d < 0 or rng.random() < exp(-d / T):  cur, f_cur = n_star, f(n_star)
    update best, T = T0 * (T1 / T0) ** (fe_used / fe_planned)
    if no new best for N batches:  kick = 3 random moves on different VMs applied to best; cur = kick
# Pilih probabilitas tiap jenis move proporsional ke keberhasilan teramati (lantai 5%) = adaptive operator selection.
```

Ini hipotesis (belum diuji): jadikan A/B melawan hill-climbing sekarang pada 5 seed. Pertahankan dua kandidat teratas menurut surrogate di tiap batch dan sebagian kecil move acak (surrogate berisik).

### R5. Objektif risiko analitik (opsional, terbukti kecil)

Hanya jika lolos gating bagian 5: aktifkan `risk_sigma=0.3`, `risk_kappa=1.0` pada `ScheduleState._vm_parts`: untuk tiap core simpan varians kumulatif `(sigma * durasi)^2`, makespan VM = max core (finish + kappa x std), dan untuk tiap task `z = lateness / std`, `P(terlambat) = Phi(z)`, `E[tardiness] = std x (phi(z) + z Phi(z))` (pakai `math.erf`). Jangan memakai skenario sampling (P5): terlalu lambat dan merugikan di SDSC.

### R6. Jangan dikerjakan (sudah diuji, hasil negatif)

Komposisi beberapa move yang membaik (D4); identifikasi panjang per-task (D5); P5 skenario noise dan bobot SLA tambahan sebagai default (D6); mengurutkan ulang antrean akhir ke EDD (D3).

## 5. Protokol eksperimen dan gating

1. Jalankan `run_all.py` 5 seed pada 6 public instance, dengan latensi FE yang realistis: gunakan `--fe-delay-ms` sekitar 9 untuk n sekitar 600 dan 16 untuk n sekitar 1000 (emulasi 5 ms terlalu optimis; skor lokal 79.5 vs graded 75). Tambahkan instance sintetis n=1000 / 64 VM untuk uji skala.
2. Ablation satu perubahan per langkah: baseline -> +R1 -> +R2 -> +R4 -> (opsional) +R5. Simpan JSON/CSV tiap langkah di `Output/`.
3. **Adopsi** perubahan hanya bila median total 5 seed naik >= 1.0 poin dan S tidak turun lebih dari 3 poin; bila tidak, simpan sebagai varian tak aktif.
4. Catat per instance: Q, S, E, K, FE terpakai, CPU, wall maksimum, dan persentase FE yang menghasilkan perbaikan.
5. Submit Graded hanya setelah hasil lokal stabil dan Test run di server tidak melewati 85% limit wall.

## 6. Deliverables

1. `program.py` final (satu file) dan tabel ablation di `NOTES.md`.
2. Hasil R3 (latensi evaluator) beserta keputusan ukuran batch.
3. `STRATEGY_CARD.md` dan `EXPLAIN.md` diperbarui: jelaskan kenapa SA tidak lagi menjadi pencari optimum (D1), apa itu Moore-Hodgson dan kenapa faktor pesimis `rho`, bagaimana evaluator dipakai sebagai penentu, dan deklarasi AI yang jujur.
4. Ringkasan jujur: apa yang naik, apa yang tidak, dan sisa risiko.
