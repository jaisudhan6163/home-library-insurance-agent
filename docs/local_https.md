# Local LAN HTTPS and camera permissions

The browser camera API requires a secure context. `http://192.168.x.x` is not secure; use the local CA and HTTPS server below. This CA is only for your own trusted devices and this development app. Do not share its private key or install its root certificate on devices you do not control.

1. Find the host's current LAN IP address, then create a local CA and a server certificate containing that address:

   ```powershell
   .venv\Scripts\python.exe generate_lan_cert.py --ip 192.168.31.26
   ```

2. Share only `certs\lan-ca.crt` with the phone using a trusted method. Install it as a trusted CA certificate:
   - Android: Settings → Security (or Security & privacy) → Encryption & credentials → Install a certificate → CA certificate. Menus vary by Android version.
   - iPhone/iPad: install the profile from Settings, then enable full trust in Settings → General → About → Certificate Trust Settings.
   - Windows host: for a local browser test, import `certs\lan-ca.crt` into the Current User Trusted Root Certification Authorities store.

   Only install this root on your own devices. Remove it when you no longer need this local HTTPS setup.

3. Start the HTTPS host:

   ```powershell
   .venv\Scripts\python.exe run_https.py
   ```

   Open `https://192.168.31.26:5443`. If the LAN IP changes, regenerate the certificate with the new IP and restart the host.

The certificate files and CA private key are ignored by Git. The app binds to all network interfaces so a LAN device can connect. If Windows Firewall prompts, allow the Python process only on a trusted Private network; do not expose this unauthenticated development app to public networks.
