# 📥 SimpanAja

Aplikasi web (PWA) sederhana untuk menyimpan video **YouTube, Shorts, Instagram Reels, dan TikTok** menjadi MP4. YouTube dan Shorts sementara disembunyikan (`YOUTUBE_ENABLED` di `index.html`) karena YouTube menolak server sewaan. Dibuat supaya orang tua bisa memakainya sendiri: tombol besar, bahasa Indonesia, tanpa iklan, tanpa pop-up.

Ada dua bagian yang perlu dipasang:

| Bagian | Isi | Tempat |
| --- | --- | --- |
| Tampilan (frontend) | `index.html`, `manifest.json`, `sw.js`, `icons/`, `fonts/` | GitHub Pages |
| Server (backend) | `backend/` (FastAPI + yt-dlp + ffmpeg) | Render, Railway, VPS, atau komputer di rumah |

GitHub Pages tidak bisa mengolah video, jadi aplikasi **baru berfungsi setelah backend dipasang**.

Pengguna **tidak perlu akun, kunci, atau pengaturan apa pun**. Pemasangan server di bawah hanya dilakukan sekali oleh pemilik aplikasi.

## 1. Pasang backend

### Pilihan A: Render (gratis)

1. Buka **[tautan pemasangan ini](https://render.com/deploy?repo=https://github.com/rimatsaniyah/simpanaja)**, lalu masuk dengan akun GitHub.
2. Ketuk **Apply** / **Deploy Blueprint**. Semua setelan sudah ada di `render.yaml`. Tunggu sampai statusnya **Live**.
3. Salin alamatnya, misalnya `https://simpanaja-xxxx.onrender.com`.
4. Buka alamat itu ditambah `/health`. Hasil yang benar memuat `"status":"ok"` dan `"ffmpeg":true`.

Server gratis tertidur setelah 15 menit tidak dipakai dan butuh sekitar semenit untuk bangun. Aplikasi membangunkannya otomatis begitu dibuka.

Alternatif: di [Railway](https://railway.com), pilih **Deploy from GitHub repo**, isi **Root Directory** dengan `/backend`, lalu **Generate Domain**.

### Pilihan B: VPS dengan Docker

```bash
git clone https://github.com/rimatsaniyah/simpanaja.git
cd simpanaja/backend
docker build -t simpanaja .
docker run -d --name simpanaja --restart unless-stopped \
  -p 127.0.0.1:8000:8000 simpanaja
```

Frontend memakai HTTPS, jadi backend juga **wajib HTTPS**. Paling mudah memakai [Caddy](https://caddyserver.com), yang mengurus sertifikatnya otomatis:

```
api.domain-anda.com {
    reverse_proxy 127.0.0.1:8000
}
```

Bila memakai Nginx, naikkan `proxy_read_timeout` menjadi `900s`. Server baru menjawab setelah video selesai diproses, sedangkan bawaan Nginx hanya 60 detik.

### Variabel backend

| Nama | Bawaan | Keterangan |
| --- | --- | --- |
| `ALLOWED_ORIGINS` | `https://rimatsaniyah.github.io` dan `localhost:8080` | Alamat frontend yang diizinkan (CORS), dipisah koma, tanpa `/simpanaja`. |
| `MAX_FILESIZE_MB` | `500` | Batas ukuran unduhan. |
| `MAX_DURATION_MIN` | `60` | Batas durasi video. |
| `JOB_TIMEOUT_SEC` | `600` | Batas waktu unduhan per video. |
| `MAX_CONCURRENT` | `2` | Jumlah unduhan bersamaan. |
| `MAX_PER_HOUR` | `30` | Batas unduhan per alamat IP per jam, supaya server tidak disalahgunakan. |
| `COOKIES_FILE` | kosong | Path `cookies.txt` untuk video yang butuh login. |

## 2. Pasang frontend di GitHub Pages

1. Di `index.html`, isi alamat backend supaya semua pengguna langsung bisa memakainya:
   ```js
   const API_BASE_URL = "https://ALAMAT-ANDA";
   ```
2. Di GitHub: **Settings** → **Pages** → **Deploy from a branch** → `main` → `/ (root)` → **Save**.
3. Buka `https://rimatsaniyah.github.io/simpanaja/`.

Bila ikon, font, atau manifest diubah, naikkan `VERSION` di `sw.js`.

## 3. Siapkan di HP orang tua (sekali saja)

1. Buka alamat aplikasi di HP-nya: **Chrome** untuk Android, **Safari** untuk iPhone.
2. Pasang di layar utama:
   - **Android:** titik tiga ⋮ → **Tambahkan ke Layar Utama** → **Instal**.
   - **iPhone:** tombol Bagikan → **Tambahkan ke Layar Utama** → **Tambah**.
3. Buka SimpanAja dari ikon di layar utama, atur nama panggilan dan ukuran huruf, lalu coba satu video bersama-sama.

Cara pakai sehari-hari: **Salin Link** di aplikasi video → **📋 Tempel Link** → **⬇️ Simpan Video**. Di Android bisa lebih singkat: ketuk **Bagikan** di videonya, lalu pilih **SimpanAja**.

Di Android video masuk ke folder Download. Di iPhone, ketuk **Simpan ke HP** lalu **Simpan Video** agar masuk ke aplikasi Foto.

## 4. Perawatan yt-dlp

YouTube, Instagram, dan TikTok sering berubah, sehingga yt-dlp perlu diperbarui. **Bila unduhan mendadak gagal semua, lakukan ini dulu:**

1. Lihat versi terbaru di [pypi.org/project/yt-dlp](https://pypi.org/project/yt-dlp/).
2. Naikkan angkanya di `backend/requirements.txt`, lalu commit. Render dan Railway akan memasang ulang sendiri.
   Sekadar *redeploy* tanpa mengubah angka bisa tetap memakai versi lama dari cache.
3. Di VPS: `git pull`, `docker build -t simpanaja .`, `docker rm -f simpanaja`, lalu ulangi `docker run`.

Versi yang sedang berjalan terlihat di `/health`.

### Batasan yang perlu diketahui

- **YouTube sering memblokir alamat IP pusat data**, termasuk Render, Railway, dan banyak VPS. Gejalanya: pesan "Server sedang dibatasi oleh platform video", atau log berisi `Sign in to confirm you're not a bot`. Memperbarui yt-dlp belum tentu membantu. Yang paling andal adalah menjalankan backend di komputer rumah (IP internet rumahan) dengan terowongan HTTPS.
- **Instagram** kadang meminta login walaupun videonya publik. `COOKIES_FILE` bisa membantu, tetapi pakai akun cadangan karena akunnya berisiko dibatasi.
- Video privat, khusus anggota, dan siaran langsung tidak bisa disimpan.
- Video ditampung di memori HP sebelum disimpan. Untuk HP lama, pilih **Hemat Kuota 480p** atau turunkan `MAX_FILESIZE_MB`.

## 5. Menjalankan di komputer sendiri

Butuh Python 3.11+ dan ffmpeg.

```bash
# Terminal 1: backend
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --port 8000

# Terminal 2: frontend, dari folder utama repo
python3 -m http.server 8080
```

Isi sementara `API_BASE_URL` di `index.html` dengan `http://localhost:8000`, lalu buka `http://localhost:8080`.

## Privasi & hak cipta

- Riwayat dan pengaturan hanya tersimpan di HP (`localStorage`). Tidak ada pelacak atau iklan.
- Server menghapus file video setelah terkirim. Sisa unduhan yang terputus dibersihkan pada permintaan berikutnya setelah lewat sekitar satu jam.
- Simpan hanya video milik sendiri atau yang sudah diizinkan, dan patuhi ketentuan tiap platform.

Font [Plus Jakarta Sans](https://github.com/tokotype/PlusJakartaSans) berlisensi SIL OFL 1.1 (`fonts/OFL.txt`).
