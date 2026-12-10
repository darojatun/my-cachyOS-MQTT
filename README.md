**CachyOS PC Monitor via MQTT — Panduan Setup**  
Tiga pihak yang terlibat:  
1. **PC Linux (CachyOS)** — menjalankan pc_monitor.py, publish data ke batunadua/pcinfo.  
2. **Web server publik** — meng-host dashboard.html (statis, tanpa backend).  
3. **Mikrotik** — mendengarkan topic batunadua/pcwol lalu menjalankan WoL.  
![](data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAnEAAAACCAYAAAA3pIp+AAAABmJLR0QA/wD/AP+gvaeTAAAACXBIWXMAAA7EAAAOxAGVKw4bAAAANklEQVR4nO3OMQ2AABAAsSPBCj5fFgpQwYwEZiywEZJWQZeZ2ao9AAD+4lyruzq+ngAA8Nr1AMTRBeEgNK9YAAAAAElFTkSuQmCC)  
**1. Di PC Linux (CachyOS)**  
# install dependensi  
 sudo pacman -S python-psutil python-paho-mqtt  
 # atau via pip bila perlu versi lebih baru:  
 # pip install psutil paho-mqtt --break-system-packages  
   
 # taruh script di lokasi permanen  
 sudo mkdir -p /opt/pc-monitor  
 sudo cp pc_monitor.py /opt/pc-monitor/  
 sudo chmod +x /opt/pc-monitor/pc_monitor.py  
   
 # pasang sebagai systemd service (auto-start tiap boot)  
 sudo cp pc-monitor.service /etc/systemd/system/  
 sudo systemctl daemon-reload  
 sudo systemctl enable --now pc-monitor.service  
   
 # cek status & log  
 systemctl status pc-monitor.service  
 journalctl -u pc-monitor.service -f  
   
Jika ingin GPU NVIDIA terbaca, pastikan nvidia-smi tersedia di PATH (driver NVIDIA sudah terpasang). Untuk GPU AMD, suhu akan otomatis ikut terbaca lewat psutil.sensors_temperatures() (paket lm_sensors disarankan: sudo pacman -S lm_sensors lalu sudo sensors-detect).  
**2. Di web server publik**  
Cukup upload dashboard.html apa adanya ke direktori web (Nginx/Apache/dsb) — murni file statis, tidak butuh backend/PHP/Node. Contoh Nginx minimal:  
server {  
     listen 80;  
     server_name your-domain-or-ip;  
     root /var/www/pc-monitor;  
     index dashboard.html;  
 }  
   
Karena kredensial MQTT tertanam langsung di HTML (sesuai permintaan — halaman ini privat & linknya tidak dibagikan), pastikan URL dashboard memang tidak disebar publik.  
**3. Di Mikrotik**  
Buat script/scheduler yang berlangganan /batunadua/pcon lewat MQTT client RouterOS (paket iot sejak RouterOS 7.x, atau via container MQTT-to-script bridge) dan menjalankan:  
/tool/wol interface=Warnet mac=70:85:C2:A1:18:40  
   
Contoh sederhana pakai fitur MQTT bawaan RouterOS 7 (/iot/mqtt):  
/iot/mqtt  
 add broker=mqtt-broker name=pc-wol-sub  
 /iot/mqtt/subscribe  
 add mqtt=pc-wol-sub topic="batunadua/pcwol" on-received=":execute {/tool/wol interface=Warnet mac=70:85:C2:A1:18:40}"  
   
(Sesuaikan nama broker MQTT dan versi RouterOS Anda — konfigurasi persis bisa berbeda antar rilis firmware.)  
![](data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAnEAAAACCAYAAAA3pIp+AAAABmJLR0QA/wD/AP+gvaeTAAAACXBIWXMAAA7EAAAOxAGVKw4bAAAAM0lEQVR4nO3KsQ0AIRAEsUW6Qij1KvnevhMSYmKQ7GiCGd09k3wBAOAVf+2o4wYAwE1qAdYuAy151mgcAAAAAElFTkSuQmCC)  
**Ringkasan topic & kredensial**  
| | | | | | |  
|-|-|-|-|-|-|  
| **Peran** | **Broker** | **Port** | **Topic** | **Username** | **Password** |   
| PC → publish info | i1792246.ala.asia-southeast1.emqxsl.com (WSS) | 8084 | /batunadua/pcinfo | myPC | p0o9i8u7 |   
| Dashboard → subscribe info & publish power | broker sama (WSS) | 8084 | /batunadua/pcinfo (sub) & /batunadua/pcon (pub) | pc | 123456 |   
| Mikrotik → subscribe power | broker sama | — | /batunadua/pcon | (sesuai config Mikrotik) | — |   
   
**Catatan**  
- Data dikirim tiap **60 detik**, dengan retain=True — begitu dashboard dibuka, ia langsung mendapat data terakhir tanpa menunggu siklus berikutnya.  
- Dashboard menandai PC **offline** otomatis bila tidak ada pesan baru > 90 detik, dan tombol daya akan berdenyut mengundang untuk ditekan.  
- Tidak ada lapisan autentikasi di halaman dashboard itu sendiri (sesuai permintaan, karena link bersifat privat) — kredensial MQTT dashboard (pc / 123456) tertanam di source HTML dan akan terlihat oleh siapa pun yang membuka "view source", jadi jangan bagikan link tersebut.  
