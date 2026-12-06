# AJ AI — Cross-Platform (Mobile & Laptops)

Built with **Python + Flet (Flutter)** so one codebase runs on **Windows, macOS, Linux, Android, iOS, and Web/PWA**.

## 1. Run on Any Laptop (Desktop App)

```powershell
.\.venv\Scripts\python.exe main.py
```

## 2. Run for Mobile Phones & Browsers (Wi-Fi / Cloud PWA)

```powershell
.\.venv\Scripts\python.exe main.py --web
```

Then open `http://<YOUR-LAPTOP-IP>:8550` on your Android phone or iPhone (or tap **Add to Home Screen** to install it as an app).

## 3. Build an Installable Android `.apk`

- **Locally** (requires Flutter + Android SDK):
  ```bash
  flet build apk
  ```
- **In the Cloud (no Android Studio needed):** Push this folder to a GitHub repo and run the included `.github/workflows/build_apk.yml` workflow to download the `.apk` artifact.
