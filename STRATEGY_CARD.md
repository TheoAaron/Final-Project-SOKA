# Strategy card — Hybrid Simulated Annealing + 2-Opt (SOKA)

## Ide algoritma
Solver memulai dari EDD-MCT: task diurutkan menurut deadline dan ditempatkan ke
VM/core eligible dengan estimasi waktu selesai paling cepat. Seed pembanding
Min-Min, long-job, slack deadline, dan cost-aware juga dibuat, lalu disaring
menggunakan surrogate.

Pencarian utamanya adalah **simulated annealing** dengan tiga jenis tetangga:
pindah task ke VM eligible lain, menukar assignment dua task yang sama-sama
memenuhi RAM, dan **2-opt** yang membalik satu segmen antrean pada satu VM.
2-opt di sini mengubah urutan eksekusi task, bukan jarak perjalanan seperti
masalah TSP.

## Penggunaan surrogate dan kalibrasi
Surrogate gratis yang memakai estimasi durasi menyaring semua kandidat.
Evaluator dipakai untuk seed EDD pertama, sebagian tetangga awal, seed
pembanding terpilih, dan kandidat terbaik secara berkala. Kunci jadwal
kanonis mencegah assignment dan urutan per-VM yang sama dikirim dua kali.

Untuk setiap FE, program menyimpan pasangan (skor surrogate, skor aktual) serta
fitur jadwal: konstanta, skor surrogate, porsi workload pada VM lebih cepat,
porsi workload XLARGE, dan porsi workload 10% task terpanjang yang ditempatkan
pada VM lebih cepat. Setelah enam observasi, regresi residual teratur
memprediksi koreksi aktual-minus-surrogate. Koreksi dibatasi ±25% skor agar
sampel kecil/noisy tidak mengalahkan surrogate. Ini mengoreksi ranking kandidat,
bukan menebak durasi aktual setiap task.

## Batasan dan komponen fitness
- **RAM:** penempatan awal dan perpindahan memakai `problem.eligible_vms(i)`.
  Swap hanya dilakukan jika kedua assignment baru eligible.
- **Deadline:** EDD menjadi seed, SLA masuk ke fitness surrogate, dan 2-opt
  mencoba urutan antrean lain. Fitness aktual dari evaluator tetap acuan akhir.
- **Cost cap / deadline global:** keduanya merupakan penalty dalam fitness,
  bukan syarat feasible mutlak. Surrogate dan evaluator menghitung penalty itu;
  solver tidak menjamin semua jadwal di bawah cost cap.
- **Fitness:** makespan, cost, imbalance, response/SLA, serta penalty dihitung
  sesuai weights/constraints instance. Delta surrogate hanya mensimulasikan
  ulang VM yang terdampak lalu menggabungkan komponen global.

## FE, CPU, dan fallback
`evaluate([schedule, ...])` memakai satu FE untuk setiap schedule. Panggilan
pertama mengevaluasi EDD-MCT; berikutnya berupa batch kecil: maksimal 4 untuk
budget ketat (<5.000 FE), 8 untuk budget normal, ditambah sampai dua tetangga
dari jadwal aktual terbaik jika masih ada budget. Pencarian berhenti pada 86%
dari CPU limit dan mengembalikan jadwal terbaik yang pernah dievaluasi aktual.
Jika fungsi solver berhenti/error, SDK tetap mengirim best feasible yang
disimpan evaluator.

## Batas hasil
Ini heuristik stokastik, bukan bukti optimum global. Skor surrogate rendah bisa
berakhir dengan SLA aktual lebih buruk karena estimasi durasi berbeda dari
aktual. Satu angka fitness evaluator tidak cukup untuk mengidentifikasi bias
durasi task satu per satu; kalibrasi hanya memanfaatkan residual jadwal yang
telah dievaluasi. Hasil public instance juga tidak menjamin hasil hidden.

## Deklarasi penggunaan AI
Copilot membantu memahami kit, merancang algoritma, menulis sebagian kode,
debug, dan menyusun dokumentasi eksperimen. Tim perlu meninjau dan memahami
setiap bagian, khususnya FE, delta fitness, aturan penerimaan annealing, 2-opt,
dan kalibrasi, untuk dapat menjelaskannya pada ujian lisan.
