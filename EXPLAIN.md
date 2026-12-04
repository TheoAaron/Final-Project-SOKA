# Panduan kode dan persiapan ujian lisan

## Peta program

`program.py` adalah satu-satunya file algoritma yang dimaksudkan untuk
submission. Judge menyediakan `soka_sdk.py` resmi saat program dijalankan.

1. **Helper antrean (`_queues`, `_normalize`, `_key`)** membuat urutan task per
   VM konsisten. Kunci kanonis membedakan jadwal yang benar-benar berbeda dan
   mencegah FE ganda; bentuk bytes mengurangi pemakaian memori cache.
2. **`DeltaSurrogate`** menyimpan komponen fitness tiap VM. Setiap move memberi
   daftar VM terdampak; hanya antrean itu yang disimulasikan ulang. Komponen
   global lalu digabung: makespan, cost, imbalance, response/SLA, penalty.
3. **`_edd_mct`, `_min_min`, dan `_greedy_variant`** membuat seed EDD-MCT,
   Min-Min heap malas, serta varian long-job, slack, dan cost-aware. Penempatan
   selalu memakai VM eligible.
4. **`_neighbor`** memindahkan task ke VM eligible, menukar assignment hanya
   jika kedua syarat RAM tetap benar, atau membalik segmen antrean satu VM
   (2-opt).
5. **`ResidualModel`** mengumpulkan hasil FE dan setelah enam observasi
   mencocokkan model residual teratur. Prediksi skor aktual dibatasi ±25% dari
   skor surrogate untuk mengurangi risiko overfit.
6. **`solve`** mengevaluasi EDD-MCT dahulu, menyaring tetangga awal dan seed
   pembanding, lalu menjalankan annealing. Suhu turun kuadratik; kandidat lebih
   buruk masih bisa diterima di awal. Guard CPU berhenti pada 86%
   `problem.cpu_limit_s`.
7. **Evaluator** dipanggil hanya di `submit`, pada baris yang menjalankan
   `evaluate(fresh)`. Setiap item dalam `fresh` menghabiskan satu FE. EDD adalah
   FE pertama. Set `evaluated` mencegah jadwal kanonis yang sama dikirim ulang;
   `evaluate.used` dan `evaluate.remaining` mengatur batch/penghentian.
8. **Return/fallback:** `solve` mengembalikan jadwal dengan fitness aktual
   terbaik. SDK juga menyimpan jadwal feasible terbaik dan mengirimkannya jika
   solver berhenti terlalu awal atau error.

## Alasan parameter
- EDD dievaluasi sebagai FE pertama; setelahnya empat tetangga yang lolos
  surrogate dan seed pembanding memberi feedback aktual sejak awal.
- Batch berukuran 4 untuk budget <5.000 FE dan 8 untuk budget normal; paling
  banyak dua kandidat tambahan berasal dari tetangga jadwal aktual terbaik.
- 72 kandidat awal dan 24 kandidat sekitar jadwal aktual terbaik per batch
  hanya memakai surrogate, bukan FE.
- Suhu awal sekitar 1,8% objective dan turun sampai batas kecil. Ini
  memungkinkan penerimaan uphill terkendali tanpa mengubah satuan fitness.
- Model residual baru dipakai setelah enam pasangan FE dan koreksinya dibatasi
  ±25% agar beberapa observasi noisy tidak mendominasi ranking.
- Guard CPU menyisakan 14% waktu untuk finalisasi/protokol judge.

## Batas validasi lokal
Oracle lokal menyembunyikan durasi aktual dari solver, tetapi boleh dipakai
`run_all.py` untuk mengukur hasil eksperimen. `judge.py run` tidak dapat
meluncurkan subprocess pada Windows ini karena `preexec_fn` hanya didukung
Unix. Karena itu `run_all.py` memanggil fungsi `solve` yang sama dengan
`Problem` dan Oracle aktual dari kit secara in-process. Cara ini memeriksa
fitness/FE, tetapi tidak memvalidasi protokol subprocess atau sandbox judge.
Lakukan Test run di server sebelum Graded run.

## 15 pertanyaan ujian dan jawaban

1. **Algoritma apa yang digunakan?**  
   Simulated annealing untuk move assignment dengan 2-opt reversal antrean,
   dibantu surrogate dan pemilihan kandidat melalui evaluator.

2. **Apa arti `assign[i]`?**  
   Indeks VM yang menjalankan task ke-i.

3. **Bagaimana urutan antrean ditentukan?**  
   `prio[i]` adalah prioritas pada VM task tersebut; angka lebih kecil berjalan
   lebih dahulu. Program menormalkan prioritas menjadi rank setelah perubahan.

4. **FE pertama digunakan untuk apa?**  
   `submit([initial])` mengevaluasi seed EDD-MCT. Satu schedule menghabiskan
   tepat satu FE.

5. **Berapa FE untuk satu batch?**  
   Satu FE untuk setiap schedule di list yang diberikan ke `evaluate`; batch
   hanya mengurangi overhead panggilan, bukan biaya FE.

6. **Mengapa perlu surrogate?**  
   `problem.surrogate` menghitung fitness dari durasi estimasi tanpa FE, sehingga
   banyak kandidat dapat disaring sebelum memakai evaluator aktual.

7. **Bagaimana menghindari FE duplikat?**  
   Assignment dan rank prioritas per-VM dikanonisasi menjadi kunci bytes yang
   disimpan di `evaluated`.

8. **Bagaimana aturan acceptance annealing?**  
   Kandidat lebih baik diterima. Kandidat lebih buruk diterima dengan peluang
   `exp(-delta / temperature)` agar pencarian dapat keluar dari optimum lokal.

9. **Apa arti 2-opt di program ini?**  
   Membalik satu segmen antrean pada satu VM; urutan selesai task/SLA berubah,
   tetapi assignment dan kelayakan RAM tidak berubah.

10. **Bagaimana constraint RAM dipatuhi?**  
    Kandidat relokasi hanya berasal dari `eligible_vms`; swap dicek pada kedua
    arah sebelum dipakai.

11. **Apakah cost cap dilarang dilampaui?**  
    Tidak sebagai constraint feasible keras. Pelampauan mendapat penalty resmi
    yang masuk ke surrogate dan evaluator aktual.

12. **Bagaimana kalibrasi berjalan?**  
    Setiap FE memberi skor aktual dan surrogate serta fitur jadwal. Regresi
    residual teratur memprediksi koreksi ranking; program tidak mengklaim
    mengetahui durasi aktual tiap task.

13. **Apa yang terjadi menjelang CPU limit?**  
    Pencarian berhenti pada 86% dari batas CPU lalu mengembalikan jadwal aktual
    terbaik. SDK juga punya fallback best-so-far.

14. **Apakah jadwal pasti optimum global?**  
    Tidak. SA dan 2-opt adalah heuristik tanpa sertifikat optimum; jadwal yang
    lebih baik mungkin ada dan surrogate dapat salah urut.

15. **Mengapa suatu keluarga data bisa mendapat skor rendah?**  
    Bias estimasi dapat mengacaukan ranking SLA/makespan, constraint RAM dapat
    membatasi pilihan, atau FE/CPU terbatas mungkin tidak menemukan jadwal lebih
    baik. Bandingkan makespan, cost, DI, SLA, checkpoint FE, dan variasi seed
    sebelum menyimpulkan penyebab.
