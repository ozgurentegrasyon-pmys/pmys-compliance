# PMYS Uyumluluk denetimi

Uyumluluk ajanlarından gelen KVKK, rekabet ve dosya bütünlüğü bulgularını panelde sunar.

[PMYS 0.1.8](https://github.com/ozgurentegrasyon-pmys/pmys/tree/v0.1.8) · [Docker Hub](https://hub.docker.com/r/cserma/pmys-compliance/tags?name=0.1.8)

## Docker ile kullanım

Modül PMYS ağ geçidi üzerinden çalışır. Oturum açma, ajan kaydı ve modüllerin birlikte başlatılması için [PMYS kurulum yönergesini](https://github.com/ozgurentegrasyon-pmys/pmys) izleyin.

Bu depo kendi başına Docker imajına dönüştürülebilir. Depo kökünde çalıştırın.

```sh
docker build -t pmys-compliance:local .
```

Servis 8000 numaralı bağlantı noktasını kullanır. PostgreSQL, canlı bildirimler için de Redis gerekir. Üretim yapılandırmasında `SECRET_KEY`, `PMYS_INTERNAL_TOKEN` ve `DATABASE_URL` değerlerini kurulum ortamından sağlayın. Modülün HTTP arabirimini PMYS ağ geçidinin özel ağında tutun.

## Lisans

PMYS uygulama kodu GNU Genel Kamu Lisansı sürüm 3 kapsamındadır. Tam metin [LICENSE](LICENSE) dosyasındadır.

Modülün statik kaynaklarında kullanılan üçüncü taraf bileşenlerin bildirimleri `THIRD_PARTY_NOTICES.txt` dosyasındadır.
