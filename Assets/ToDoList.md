# PERAN
Kamu adalah AI engineer yang membantu saya mengerjakan Final Project mata kuliah
"Strategi Optimasi Komputasi Awan": kontes "Hybrid Task Scheduling 2026" (SOKA Judge).
Kerjakan bertahap sesuai to-do list di bawah, dan jangan loncat tahap.

# MASALAH (ringkasan soal)
- Ada N task dan M VM (SMALL 1 core 1x, MEDIUM 1 core 2x, LARGE 2 core 2x, XLARGE 2 core 4x;
  VM 2 core menjalankan 2 task bersamaan; tarif makin mahal makin cepat). Non-preemptive.
- Output program: untuk tiap task i, assign[i] = indeks VM, prio[i] = prioritas
  (angka kecil dijalankan lebih dulu di VM itu).
- Fitness (MAKIN KECIL MAKIN BAGUS):
  fitness = 0.35*M/M_LB + 0.25*C/C_LB + 0.1*DI + 0.3*SLA + 3.0*penalty
  M = makespan; C = sum(execution time x tarif VM); DI = (beban VM terberat - teringan)/rata-rata;
  SLA = rata-rata tardiness/M_LB + porsi task terlambat (> deadline + 0.05 s);
  penalty = (cost - cost_cap)/cost_cap bila cost melewati cost cap. M_LB dan C_LB ada di file instance.
- Constraint RAM: task hanya boleh di VM yang RAM-nya cukup -> problem.eligible_vms(i). WAJIB dipatuhi.
- Durasi aktual task TIDAK diketahui. Kita hanya tahu estimasi (sering meleset; job pendek biasanya
  di-overestimate). Ada dua sumber fitness:
  (a) problem.surrogate = fitness dari estimasi, GRATIS dan tak terbatas, tapi hanya perkiraan.
  (b) evaluator = fitness aktual, setiap panggilan menghabiskan 1 FE (termasuk schedule yang sama
      dikirim dua kali). Budget FE terbatas (mis. 1.500 FE tight s.d. 20.000 FE normal).
- Jika CPU time limit (15-40 detik tergantung instance) atau budget FE habis, yang dipakai adalah
  schedule terbaik yang pernah dievaluasi evaluator.
- Aturan teknis: SATU file .py per submission; log ditulis ke stderr (print(..., file=sys.stderr)),
  JANGAN ke stdout.
- GUNAKAN ALGORITMA HYBRID SIMULATED ANNEALING + 2 opt

# CARA PENILAIAN (jadikan acuan desain)
Program dijalankan di 9 hidden instance x 3 random seed. Anchor: random=10, best heuristic
(Max-Min + urutan EDD)=50, GA standar=80, BKS=100 (interpolasi linear).
Nilai = 0.60*Q + 0.10*S + 0.15*E + 0.15*K
- Q (Quality): fitness akhir vs anchor.
- S (Consistency): koefisien variasi fitness antar-seed (<=0.5% -> 100, >=5% -> 0). Hasil harus STABIL.
- E (Efficiency): kualitas best-so-far saat FE terpakai 10%, 25%, 50%. Schedule bagus harus
  didapat CEPAT, jangan boros FE di awal.
- K (Compliance): violation = SLA + 3.0*penalty; paling patuh=100, best heuristic=50, random=0.
Hidden instance: H-G1..3 (GoCJ), H-R1..3 (Synthetic), H-S1..3 (SDSC); ukuran 300-1000 task,
20-64 VM, tier tight dan normal.

# ATURAN KERJA UNTUK KAMU
1. Jangan menebak API. BACA dulu soka-kit (soka_sdk, examples/local_search.py, judge.py, instances/)
   sebelum menulis algoritma.
2. Kode harus bersih, modular, dan diberi komentar yang menjelaskan "kenapa", karena saya akan
   diuji lisan dan harus bisa menjelaskan tiap bagian (mis. "baris ini memanggil evaluator, berapa
   FE terpakai?"). Hindari kode yang terlalu rumit atau tidak bisa saya jelaskan.
2b. Rancang algoritma orisinal dan terarah, jangan template GA/PSO generik. Ada pemeriksa kemiripan
   yang membandingkan kode dengan jawaban chatbot AI. GA/PSO besar yang boros FE dan mengabaikan
   selisih estimasi vs aktual adalah jebakan.
3. Semua keputusan dan hasil eksperimen dicatat di file NOTES.md.
4. Setiap perubahan algoritma harus diuji di public instance dan dibandingkan dengan anchor.

# TO-DO LIST

## Fase 0 - Pemahaman kit
- [x] Baca soka-kit yang relevan: SDK, examples/local_search.py, judge.py, Oracle, scoring, dan format instance JSON.
- [x] Tuliskan di NOTES.md ringkasan API: cara mengambil data task/VM, cara memanggil surrogate,
      cara memanggil evaluator, cara membaca sisa FE, cara mengembalikan assign/prio, dan cara
      memeriksa waktu CPU.
- [x] Jalankan contoh local_search.py di P-G-T dan catat fitness-nya sebagai baseline (in-process karena CLI kit memakai preexec_fn Unix-only).
- [x] Buat skrip kecil run_all.sh / run_all.py yang menjalankan program di keenam public instance
      (P-G-N, P-G-T, P-R-N, P-R-T, P-S-N, P-S-T) dengan beberapa seed, lalu mencetak tabel:
      fitness per instance vs anchor (random/heuristic/GA/BKS) dan perkiraan skor Q.

## Fase 1 - Fondasi (heuristik + kepatuhan)
- [x] Implementasikan evaluasi surrogate yang efisien (cache; hindari hitung ulang penuh bila bisa
      incremental).
- [x] Implementasikan heuristik awal: Max-Min (atau Min-Min/Sufferage sebagai pembanding) dengan
      urutan prio EDD (deadline paling awal lebih dulu), HANYA pada VM yang eligible (RAM cukup).
- [x] Pastikan schedule selalu feasible (constraint RAM) dan perhatikan cost cap pada instance
      yang punya cap.
- [x] Kirim heuristik awal ke evaluator (cukup 1 FE) agar best-so-far sudah bagus sejak FE paling
      awal -> membantu skor Efficiency (E). Catat fitness-nya vs anchor "heuristic".
- [x] Bandingkan beberapa varian heuristik dengan surrogate (gratis), pilih yang terbaik sebagai
      titik awal. Buat deterministik atau seed-stabil.

## Fase 2 - Optimasi memakai surrogate (gratis)
- [x] Bangun local search / simulated annealing / iterated local search di atas SURROGATE:
      move = pindah task ke VM eligible lain, tukar dua task, ubah prio (mis. swap urutan).
      Mulai dari solusi heuristik Fase 1.
- [x] Pakai delta-evaluation (hitung ulang hanya VM yang terpengaruh) agar bisa menjelajah banyak
      kandidat dalam batas CPU time (15-40 detik). Pasang time guard (berhenti sebelum limit).
- [x] Tangani komponen fitness secara eksplisit: makespan, cost, DI, SLA (tardiness + porsi
      terlambat), penalty cost cap. Jangan hanya optimasi makespan.
- [x] Jaga hasil tetap stabil antar-seed (variasi kecil) -> skor Consistency (S). (CV public 0.20%-1.32%.)

## Fase 3 - Penggunaan evaluation budget secara cerdas (inti tantangan)
- [x] Rancang loop: generate banyak kandidat -> saring pakai surrogate -> kirim hanya top-K
      kandidat ke evaluator (hemat FE). Jangan pernah mengirim schedule yang sama dua kali
      (simpan cache hash schedule).
- [x] Alokasikan budget FE bertahap supaya kualitas naik cepat di 10%/25%/50% budget
      (skor E), bukan hanya di akhir.
- [x] Manfaatkan selisih surrogate vs evaluator: kumpulkan pasangan (fitness surrogate, fitness
      aktual) dari FE yang sudah dipakai, lalu kalibrasi. Contoh: ranking surrogate masih bisa
      dipercaya? Apakah task pendek di-overestimate sehingga estimasi durasi perlu dikoreksi
      (mis. faktor skala per kelompok durasi) lalu surrogate diperbaiki?
- [x] Gunakan hasil evaluator untuk memperbaiki model/kalibrasi, lalu lanjutkan pencarian dengan
      surrogate yang sudah dikoreksi (hybrid surrogate-assisted search).
- [x] Sesuaikan strategi untuk tier "tight" (FE sedikit: mis. 1.500) vs "normal" (FE banyak):
      parameter K, ukuran batch, dan kapan memakai FE harus bergantung pada sisa budget dan N task.
- [x] Tambahkan fallback: jika CPU time hampir habis, pastikan schedule terbaik yang sudah
      dievaluasi tidak hilang.

## Fase 4 - Kepatuhan, ketahanan, skala
- [x] Verifikasi: jadwal final feasible RAM; semua public instance tidak memiliki cost cap (fitness tetap memuat penalty umum).
      (kalau mungkin), jumlah task terlambat dan tardiness minimal.
- [x] Uji di semua public instance (6) x minimal 3 seed. Hitung rata-rata, simpangan baku, dan
      koefisien variasi fitness antar-seed.
- [x] Uji skala synthetic 1000 task / 64 VM: selesai feasible dalam 2.59 s pada guard CPU 3 s; hidden H-G3/H-R3/H-S3 tidak tersedia lokal.
- [x] Uji edge case public: instance tanpa cost cap, RAM lebih ketat, dan tier tight.
- [x] Pastikan log program ke stderr dan file solver `program.py` tunggal.

## Fase 5 - Iterasi berbasis data
- [x] Buat tabel hasil: per public instance, fitness vs anchor (random/heuristic/GA/BKS) dan
      perkiraan Q, S, E, K, serta nilai total = 0.60Q + 0.10S + 0.15E + 0.15K.
- [x] Identifikasi instance terlemah (P-R-N) dan analisis komponen weighted fitness mana yang buruk (NOTES.md).
- [x] Lakukan ablation singkat: heuristik saja vs + local search surrogate vs + seleksi evaluator
      vs + kalibrasi. Catat kontribusi tiap komponen (berguna untuk ujian lisan).
- [ ] Ulangi sampai hasil mendekati/melewati anchor GA (80) dengan konsisten. (Median baru melewati GA pada P-S-T.)

## Fase 6 - Dokumentasi dan persiapan ujian lisan
- [x] Tulis STRATEGY_CARD.md berisi: (1) ide algoritma, (2) cara memakai evaluation budget dan
      surrogate, (3) cara menangani deadline, cost cap, dan RAM, (4) deklarasi penggunaan AI
      yang JUJUR (konsep / debug / menulis kode), sesuai kenyataan.
- [x] Tulis EXPLAIN.md: penjelasan bagian kode, di mana evaluator dipanggil,
      berapa FE yang dipakai tiap fase, kenapa parameter dipilih, dan jawaban untuk pertanyaan
      seperti "kenapa Quality terendah di instance X?".
- [x] Siapkan daftar 15 kemungkinan pertanyaan ujian lisan beserta jawabannya berdasarkan kode
      final.

## Fase 7 - Submit
- [ ] Final check dengan CLI judge: `python judge.py run ...` pada semua public; harness Windows gagal pada `preexec_fn` (validasi in-process via `run_all.py` sudah selesai).
      pada semua public instance.
- [x] Siapkan program final (1 file .py) dan STRATEGY_CARD.md untuk saya. Test run di server
      (max 1 per 2 menit) dan Graded run (10 per hari, satu berjalan sekaligus) dilakukan OLEH SAYA
      di halaman Submit, jadi berikan instruksi singkat dan hasil yang harus saya cek di log.

# OUTPUT YANG SAYA HARAPKAN DARI KAMU
1. program.py (satu file, siap submit)
2. NOTES.md (log eksperimen), STRATEGY_CARD.md, EXPLAIN.md
3. Tabel hasil perbandingan vs anchor di semua public instance
4. Ringkasan singkat di akhir setiap fase: apa yang dikerjakan, hasilnya, dan langkah berikutnya

Mulai dari Fase 0. Setelah selesai tiap fase, laporkan ringkasan sebelum lanjut ke fase berikutnya.