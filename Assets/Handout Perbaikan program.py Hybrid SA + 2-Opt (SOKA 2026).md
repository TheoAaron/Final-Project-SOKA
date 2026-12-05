# Handout Perbaikan program.py: Hybrid SA + 2-Opt (SOKA Hybrid Task Scheduling 2026)

Untuk agentic AI pengerja repo TheoAaron/Final-Project-SOKA. Disiapkan 5 Des 2026.

## 0. Cara memakai handout ini

Baca seluruhnya dulu. Kerjakan berurutan P1 sampai P8. Setelah setiap perbaikan, jalankan eksperimen (bagian 5), catat hasilnya di NOTES.md, dan jangan lanjut bila hasil memburuk tanpa alasan yang jelas. **Algoritma inti TETAP Hybrid Simulated Annealing + 2-Opt.** Semua perbaikan di bawah memperbaiki cara SA dan 2-opt dijalankan, bukan menggantinya.

Aturan tetap:

- Satu file `program.py`. Log hanya ke stderr.
- Solver TIDAK boleh membaca `*.oracle.json`. File itu hanya boleh dipakai untuk analisis offline.
- Kode harus bisa dijelaskan mahasiswa di ujian lisan: beri komentar yang menjelaskan *kenapa*, hindari trik yang tidak bisa dipertanggungjawabkan.
- Perbarui `STRATEGY_CARD.md` dan `EXPLAIN.md` sesuai kode final, dan jaga deklarasi penggunaan AI tetap jujur.
- Jangan mengganti algoritma dengan GA/PSO generik.

## 1. Kondisi saat ini

- Submission test #132 pada P-G-N: fitness 1.2485 (anchor: heuristik 1.299, GA 1.168, BKS 1.095), hanya 1,288 dari 12,000 FE terpakai, wall 27.9 s. Nilai keseluruhan sekitar 65.
- Hasil lokal di NOTES.md (median 3 seed): total per instance 61.5 sampai 83.6, dengan Q rendah (56 sampai 76).
- Hanya P-S-T yang mengalahkan anchor GA.

## 2. Temuan diagnosis (terukur, direproduksi lokal pada P-G-N seed 1)

**T1. SA terlalu panas dan tidak pernah mendingin.** Suhu awal `0.018 x |rank|` sekitar 0.02, sedangkan median delta move uphill hanya sekitar 0.0007. Akibatnya 80 sampai 90 persen move diterima pada iterasi 0 sampai 6.000. Rata-rata surrogate proposal naik dari 1.21 menjadi 1.49 sampai 1.58 (random walk), lalu hanya turun ke sekitar 1.37 saat suhu akhirnya turun. SA tidak pernah kembali ke kualitas awalnya (1.157). Jadwal pendinginan berbasis jumlah iterasi (`iterasi / max(1000, 18*n)` = 10.800 untuk n=600), padahal di judge hanya tercapai sekitar 5.000 iterasi, jadi suhu berhenti di sekitar 28 persen dari suhu awal dan masih panas.

**T2. Rank SA tidak konsisten.** Akseptansi memakai `rank` (surrogate ditambah koreksi model residual yang di-refit setiap FE), tetapi `current_rank` dihitung dengan versi model lama. Delta membandingkan dua model yang berbeda.

**T3. Optimizer's curse (temuan terpenting).** Program mengoptimasi ESTIMASI, padahal estimasi per-task berisik: rasio aktual/estimasi per kuintil memiliki P10 sampai P90 sekitar 0.35 sampai 1.56. Terukur: jadwal dengan surrogate terbaik hasil SA (1.058) ternyata AKTUAL 1.299 (lebih buruk dari heuristik), sedangkan kandidat terbaik lewat FE 1.207. Meminimalkan surrogate lebih keras tidak otomatis lebih bagus. Koreksi skala global juga tidak menolong: median rasio per kuintil bervariasi sekitar 0.77 sampai 1.23 (GoCJ), dan pada SDSC task terbesar under-estimated sekitar 1.39x.

**T4. Throughput sangat rendah.** Sekitar 600 iterasi per detik (n=600). Hasil profiling: sekitar 51 persen waktu di `_normalize`/`_queues` (sort seluruh n task per move), sekitar 38 persen di `_key` (normalize lagi), ditambah `_features` O(n), `_pick_task` yang sort O(n log n) tiap panggilan, daftar kandidat swap O(n), dan `_vm_parts` yang memindai semua task. Seharusnya biaya per move hanya O(panjang antrean VM yang terdampak).

**T5. FE nyaris tidak dipakai di tier normal** (1,288 dari 12,000 di judge). Evaluator adalah satu-satunya sumber kebenaran. Di tier tight sebaliknya: 1,500 FE habis dalam sekitar 6 s dari 15 s CPU, jadi di sana yang menentukan adalah kualitas penyaringan kandidat.

**T6. Tidak ada guard wall-clock.** Limit wall = 2x limit CPU (P-G-N: 50 s). Run judge memakai 27.9 s wall dengan CPU sekitar 21.5 s, berarti overhead evaluator/IPC sekitar 5 ms per FE. Jika FE dinaikkan ke ribuan, 12,000 FE bisa sekitar 60 s dan terkena TLE. Wajib ada guard `time.perf_counter()`.

**T7. Objektif tidak selaras dengan skor.** Compliance (K, 15 persen) memakai violation = SLA + 3 x penalty. SLA kita sekitar 0.10 versus Rbest sekitar 0.016 (K hanya 63 sampai 75).

**T8. Model residual belum terbukti membantu.** Regresi 5 fitur dengan koreksi sampai plus/minus 25 persen surrogate dan intercept bebas; ablation satu seed (1.1804 vs 1.1644) masih di dalam noise. Ada juga threshold hard-coded `mips >= 1000`.

**T9. 2-opt tidak terarah.** Membalik segmen acak yang panjang pada antrean yang sudah terurut EDD hampir selalu memperburuk SLA.

## 3. Bukti dari prototipe cepat (1 seed, in-process oracle)

| Instance | Baseline NOTES (median 3 seed) | Prototipe | Q baseline → prototipe |
| --- | --- | --- | --- |
| P-G-N | 1.2354 | 1.1983 | 64.6 → 73.1 |
| P-R-N | 1.0623 | 1.0214 | 56.0 → 65.7 |
| P-S-N | 1.5782 | 1.5661 | 63.4 → 66.8 |
| P-S-T | 1.5006 | 1.4744 | 84.8 → 90.4 |
| P-G-T | 1.1734 | 1.1833 | 75.7 → 72.7 (1 seed, dalam noise; instance tight FE-bound) |

Prototipe hanya berisi: (a) T0 dikalibrasi dari delta nyata dan pendinginan berbasis waktu CPU sampai 45 persen waktu, (b) akseptansi pada surrogate mentah dan start dari seed dengan surrogate terbaik, (c) sisa waktu untuk local search berpandu evaluator. Struktur data belum diubah, jadi masih lambat dan ruang perbaikan besar (P2). Angka ini indikatif, bukan bukti final: wajib diverifikasi ulang multi-seed.

## 4. Perbaikan (urut prioritas)

### P1. Annealing yang benar (wajib)

- Kalibrasi T0 dari skala delta move pada instance itu: sampel 300 move dari solusi awal, ambil median delta yang uphill, `T0 = median / 1.2` (median uphill diterima sekitar 30 persen), `T1 = 0.02 * T0`.
- Pendinginan geometrik berbasis WAKTU CPU, bukan jumlah iterasi.
- Akseptansi memakai surrogate MENTAH. Model residual (jika dipertahankan) hanya dipakai untuk memeringkat kandidat yang akan dikirim ke FE, tidak untuk akseptansi.
- Start dari seed dengan surrogate terbaik (bukan selalu EDD). Pertimbangkan restart dari state surrogate terbaik bila stagnan.

```python
ups = sorted(d for d in sampled_deltas if d > 0)
T0 = ups[len(ups) // 2] / 1.2
T1 = 0.02 * T0
frac = min(1.0, (time.process_time() - sa_start) / (sa_deadline - sa_start))
T = T0 * (T1 / T0) ** frac           # hitung ulang tiap ~20 iterasi
d = raw_score - current_raw
if d <= 0 or rng.random() < math.exp(-d / T):
    accept()
```

### P2. Struktur data incremental (dampak throughput terbesar)

- Simpan state persisten: `assign`, `queues` (list task per VM, urut eksekusi), dan `parts[vm]` (komponen fitness per VM). Hasilkan `prio` (rank di antrean) hanya saat akan dikirim ke evaluator atau dikembalikan.
- Setiap move (relocate, swap, 2-opt) hanya menyentuh antrean VM terdampak dan menghitung ulang `parts` untuk VM itu saja (O(panjang antrean)). Gunakan apply/undo atau salin antrean terdampak saja, bukan seluruh state.
- Hapus `_normalize`, `_queues`, dan `_key` dari jalur per-iterasi. Hitung kunci duplikat HANYA untuk kandidat yang benar-benar akan dikirim ke FE (mis. hash dari tuple antrean per VM, di-cache per VM).
- `_pick_task`: jangan sort ulang; precompute daftar tugas urgent sekali. Kandidat swap: ambil sampel acak dengan retry, bukan membangun list O(n).
- `_features`: hitung incremental atau buang bila model residual dibuang.
- Validasi: skor incremental harus sama dengan `problem.surrogate` (toleransi 1e-9) pada ratusan move acak di tiga famili. Target: minimal 5x iterasi per detik dari kondisi sekarang (ukur dan laporkan).

### P3. Fase local search berpandu evaluator (inti hybrid)

Surrogate dipakai untuk menyaring, evaluator untuk memutuskan. Bagi waktu CPU: sekitar 40 sampai 50 persen untuk SA (P1), sisanya untuk loop berikut dari `best_actual` (tetap memakai move relocate, swap, dan 2-opt):

```python
while evaluate.remaining > 0 and not out_of_time():
    base, base_state = best_actual, best_actual_state
    pool = []
    for _ in range(K):                       # K = 60 sampai 200
        cand, aff = neighbor(base)           # relocate / swap / 2-opt
        pool.append((surrogate_delta(cand, base_state, aff), cand))
    pool.sort(key=lambda x: x[0])
    batch = [c for _, c in pool[:12]] + random.sample(pool[12:], 4)  # sebagian eksplorasi
    submit(batch)                            # FE; perbarui best_actual bila lebih baik

def out_of_time():
    return (time.process_time() >= cpu_deadline or
            time.perf_counter() - wall0 >= 0.85 * problem.time_limit_s)
```

Catatan: sebagian kandidat sengaja acak karena surrogate berisik (T3). Setelah P2 selesai, naikkan K dan jumlah iterasi. Opsional: di akhir fase ini izinkan SA bersuhu rendah pada fitness AKTUAL (menerima sedikit lebih buruk) untuk keluar dari optimum lokal.

### P4. Tier tight (FE-bound)

Di P-G-T/P-S-T/P-R-T/H-\*1 tier tight, FE habis jauh sebelum CPU habis. Gunakan CPU sisa untuk menyaring lebih banyak neighbor per batch (K lebih besar, batch kecil sekitar 8 agar adaptif), dan pastikan 10 persen FE pertama (checkpoint Efficiency, hanya 150 FE untuk 1,500) sudah berisi kandidat terbaik: seed terbaik, neighbor hasil penyaringan SA, lalu langsung masuk loop P3.

### P5. Surrogate yang lebih tahan noise (eksperimen, terima hanya bila terbukti)

Untuk melawan T3, uji objektif SA berupa rata-rata surrogate atas S=3 sampai 5 skenario panjang task yang disampel sekali per run dengan multiplier lognormal (sigma sekitar 0.3; lihat `estimate_error` di `calibration.json`, gunakan sample yang sama selama run agar perbandingan konsisten). Biaya per iterasi naik S kali, jadi pakai hanya setelah P2. Adopsi hanya bila median fitness AKTUAL membaik konsisten pada 5 seed.

### P6. Objektif yang selaras dengan skor (eksperimen)

Skor = 0.60 Q + 0.15 K + ... Menurunkan SLA menaikkan K secara langsung, di luar bobot 0.3 yang sudah ada di fitness. Bobot SLA tambahan yang setara dengan skor:

`w_extra = (0.15 * 50 / (R1 - Rbest)) / (0.60 * 30 / (A1 - A2))`

Untuk P-G-N sekitar 0.40. Cek apakah `problem.raw` memuat `anchors` dan `compliance_refs`; bila tidak, uji konstanta sekitar 0.2 sampai 0.4. Pakai fitness + `w_extra * SLA` sebagai objektif internal (SA dan pemilihan FE), tetapi laporkan fitness resmi. Adopsi hanya bila total skor naik.

### P7. 2-opt yang terarah

Pertahankan 2-opt sebagai reversal segmen, tetapi: panjang segmen pendek (2 sampai 8), pilih antrean yang mengandung task terlambat (menurut surrogate) dengan probabilitas lebih tinggi, dan tambahkan varian adjacent-swap/or-opt kecil. Ukur kontribusinya dengan ablation (dengan vs tanpa 2-opt pada budget CPU yang sama).

### P8. Keamanan dan stabilitas

- Guard wall-clock pada semua loop (lihat P3). Emulasikan overhead 5 ms per FE saat uji lokal (misalnya `time.sleep(0.005)` di evaluator lokal) agar tidak TLE di judge.
- `evaluate.best` sudah dijamin SDK, tetapi pastikan `solve` selalu mengembalikan `best_actual`.
- Tangani `BudgetExhausted` tanpa kehilangan hasil. Semua move hanya ke VM yang eligible (RAM).
- Buang threshold hard-coded (mis. `mips >= 1000`); semua nilai diturunkan dari data instance.
- Tes skala: 1000 task / 64 VM harus selesai di bawah 90 persen limit CPU dan 85 persen limit wall.

## 5. Protokol eksperimen

1. Perbaiki `run_all.py` agar menjalankan 5 seed (1 sampai 5) di enam public instance dan mencetak: fitness median, Q, S, E, K, total, rata-rata FE, CPU, dan jumlah iterasi SA.
2. Ablation berurutan, satu perubahan per langkah: baseline → +P1 → +P2 → +P3 → (opsional) +P5/P6/P7. Catat tiap tabel di NOTES.md.
3. Jalankan juga dengan emulasi overhead FE 5 ms (P8) dan catat wall time maksimum.
4. Jangan menyimpulkan dari satu seed. Perbaikan dianggap nyata bila median 5 seed membaik dan tidak merusak S.

## 6. Kriteria sukses

- Median Q minimal setara GA (80) pada sedikitnya 4 dari 6 public instance, dan total rata-rata naik jelas dari baseline (sekitar 70.7 di NOTES.md).
- S minimal 90, tidak ada run infeasible, CPU di bawah 90 persen limit, wall di bawah 85 persen limit.
- Iterasi per detik naik minimal 5x dibanding sebelum P2.

## 7. Deliverables

1. `program.py` final (satu file) dan hasil ablation di NOTES.md.
2. `STRATEGY_CARD.md` dan `EXPLAIN.md` diperbarui sesuai kode final, termasuk jawaban untuk pertanyaan seperti: kenapa surrogate terbaik bukan jadwal aktual terbaik, kenapa suhu dikalibrasi, di baris mana evaluator dipanggil dan berapa FE per fase.
3. Ringkasan singkat per perbaikan: apa yang diubah, hasil ukur sebelum dan sesudah, dan risiko yang tersisa.
