<p align="center">
  <img src="docs/assets/logo.svg" width="88" alt="FinFlow logo">
</p>

<h1 align="center">FinFlow – Dağıtık Bankacılık ve Ödeme Motoru</h1>

> 🇬🇧 English: [README.md](README.md)

**FinFlow**, modern bir bankanın parayı nasıl hareket ettirdiğini gösteren, açık kaynaklı ve üretim odaklı bir
**simülasyondur**: çift taraflı defter, idempotent ödeme API'leri, Kafka tabanlı saga orkestrasyonu ve telafi
adımları, transactional outbox deseni, hibrit (kural + Isolation Forest) dolandırıcılık tespiti, sürekli mutabakat,
tam gözlemlenebilirlik ve bir hata simülasyon laboratuvarı içeren olay güdümlü bir mikroservis platformu.

> ⚠️ **Eğitim amaçlı simülasyon.** FinFlow gerçek para işlemez, gerçek banka hesaplarına bağlanmaz ve yalnızca
> sentetik veri kullanır. Herhangi bir yasal uyumluluk veya PCI DSS sertifikası iddiası yoktur. Dolandırıcılık
> modeli eğitim amaçlı bir gösterimdir; doğrulanmış bir üretim sistemi değildir.

---

## Öne çıkanlar
| Alan | FinFlow neyi gösterir |
|---|---|
| **Defter** | Yalnızca eklenebilir çift taraflı yevmiye, veritabanı tetikleyicileriyle denge ve değişmezlik, telafi kayıtları, mizan |
| **Ödemeler** | Transfer, cüzdan transferi, simüle para yatırma/çekme, zamanlanmış transfer, iptal, ters kayıt, iade, zorunlu durum makinesi |
| **Idempotency** | İstemci ve işlem bazında `Idempotency-Key`, parmak izi, uyumsuzlukta `409`, veritabanı benzersiz anahtarıyla eşzamanlılık güvenliği |
| **Dağıtık işlemler** | Kafka üzerinde kalıcı durumlu orkestrasyonlu saga, zaman aşımı, idempotent yeniden gönderim, telafi, takılı saga tespiti |
| **Mesajlaşma** | Her serviste outbox, inbox ile tekilleştirme, üstel geri çekilmeli retry topic'leri, DLQ, lag izleme |
| **Tutarlılık** | Satır kilitleri, CHECK kısıtları, benzersiz işlem kimlikleri – eşzamanlılık testleri çift harcama olmadığını kanıtlar |
| **Dolandırıcılık** | 7 davranışsal kural + sentetik veriyle eğitilmiş Isolation Forest, risk seviyeleri, manuel inceleme, isteğe bağlı LLM açıklaması |
| **Mutabakat** | Defter ile hesap bakiyeleri, bekleyen ödemeler, takılı sagalar, outbox birikimi, süresi dolmuş rezervasyonlar için periyodik kontrol |
| **Güvenlik** | RS256 JWT + yenileme rotasyonu, 5 rol + nesne düzeyi yetkilendirme, hız sınırlama, denetim kaydı, maskeleme |
| **Gözlemlenebilirlik** | Korelasyon kimlikli JSON loglar, OpenTelemetry → Jaeger, Prometheus, Grafana panosu, uyarı kuralları |
| **Hata laboratuvarı** | Otomatik doğrulamalı 11 senaryo (çökme, defter kesintisi, Kafka kesintisi, yinelenen mesaj, zaman aşımı, saga hatası …) |
| **Arayüz** | React + TypeScript + Tailwind + shadcn/ui, açık/koyu tema, **İngilizce ve Türkçe** |

## Mimari
Her servis kendi veritabanına (ayrı PostgreSQL veritabanı **ve** rol) sahiptir; hiçbir servis başka bir servisin
verisine dokunmaz. Servisler arası iletişim Kafka üzerinden yapılır. Ayrıntılar ve diyagramlar:
[ARCHITECTURE.md](ARCHITECTURE.md) (Türkçe özet sonda), [README.md](README.md#architecture) (Mermaid diyagramları).

| Servis | Teknoloji | Sorumluluk |
|---|---|---|
| API Gateway | FastAPI | Yönlendirme, JWT ön doğrulama, hız sınırlama, devre kesici, sağlık, hata simülasyonu |
| Identity | Django + DRF | Kayıt, giriş, JWT, roller, denetim kayıtları, yönetici ayarları |
| Account | Django + DRF | Hesaplar, operasyonel bakiyeler, fon rezervasyonu (çift harcama koruması) |
| Payment | FastAPI + Celery | Ödeme API'si, idempotency, yaşam döngüsü, zamanlanmış transferler |
| Orchestrator | FastAPI | Saga orkestrasyonu, zaman aşımı, telafi, kurtarma |
| Ledger | FastAPI | Çift taraflı defter (finansal doğruluk kaynağı) |
| Fraud | FastAPI + scikit-learn | Kurallar + Isolation Forest, manuel inceleme, açıklamalar |
| Notification | FastAPI | Uygulama içi ve simüle e-posta bildirimleri |
| Reporting | Django + DRF + Celery | Raporlar, CSV/PDF, pano metrikleri, mutabakat, Kafka olay gezgini |

## Ürün turu
Çalışan `docker compose` ortamında, tohumlanmış sentetik verilerle kaydedilmiştir.

<table>
<tr><td width="50%"><img src="docs/gifs/01-login-dashboard.gif" alt="Tek tıkla demo girişi (yönetici bilgileri dolu) → platform genel görünümü"><br><sub>Tek tıkla demo girişi (yönetici bilgileri dolu) → platform genel görünümü</sub></td><td width="50%"><img src="docs/gifs/02-transfer-flow.gif" alt="Müşteri transferi: idempotent gönderim → COMPLETED olana kadar canlı yaşam döngüsü"><br><sub>Müşteri transferi: idempotent gönderim → COMPLETED olana kadar canlı yaşam döngüsü</sub></td></tr>
<tr><td width="50%"><img src="docs/gifs/03-payment-lifecycle.gif" alt="Ödeme yaşam döngüsü: durum makinesi yolu, ters kayıt ve saga kulvarları"><br><sub>Ödeme yaşam döngüsü: durum makinesi yolu, ters kayıt ve saga kulvarları</sub></td><td width="50%"><img src="docs/gifs/04-ledger-explorer.gif" alt="Canlı mizanlı çift taraflı defter gezgini"><br><sub>Canlı mizanlı çift taraflı defter gezgini</sub></td></tr>
<tr><td width="50%"><img src="docs/gifs/05-fraud-review.gif" alt="Dolandırıcılık izleme → açıklanabilir kural isabetleriyle manuel inceleme"><br><sub>Dolandırıcılık izleme → açıklanabilir kural isabetleriyle manuel inceleme</sub></td><td width="50%"><img src="docs/gifs/06-service-health.gif" alt="Servis sağlığı: devre kesiciler, outbox birikimi, tüketici gecikmesi"><br><sub>Servis sağlığı: devre kesiciler, outbox birikimi, tüketici gecikmesi</sub></td></tr>
<tr><td width="50%"><img src="docs/gifs/07-kafka-events.gif" alt="DLQ konuları ve ham zarflar dahil Kafka olay gezgini"><br><sub>DLQ konuları ve ham zarflar dahil Kafka olay gezgini</sub></td><td width="50%"><img src="docs/gifs/08-failure-simulation.gif" alt="Hata laboratuvarı: zaman aşımı sonrası tekrar istek → doğrulandı, çift tahsilat yok (2× hız)"><br><sub>Hata laboratuvarı: zaman aşımı sonrası tekrar istek → doğrulandı, çift tahsilat yok (2× hız)</sub></td></tr>
<tr><td width="50%"><img src="docs/gifs/09-reconciliation.gif" alt="Mutabakat: hesaplar, defter, ödemeler ve sagalar karşılaştırılır"><br><sub>Mutabakat: hesaplar, defter, ödemeler ve sagalar karşılaştırılır</sub></td><td width="50%"><img src="docs/gifs/10-turkish-dark-mode.gif" alt="Tam Türkçe arayüz ve koyu tema"><br><sub>Tam Türkçe arayüz ve koyu tema</sub></td></tr>
</table>

## Doğrulama durumu (2026-12-05)
~2.200 Python testi ve 95 arayüz testi geçiyor; `docker compose up --build` boş durumdan 2 dakikadan kısa sürede
sağlıklı ayağa kalkıyor; uçtan uca kontroller 30/30; hata senaryoları 11/11. Yük testi sonuçları:
[docs/benchmarks.md](docs/benchmarks.md).

## Hızlı başlangıç
Gereksinim: konteynerler için ~8 GB belleğe sahip Docker.
```bash
cp .env.example .env          # isteğe bağlı – varsayılanlar yerel demo için yeterlidir
docker compose up --build
```
| Adres | Açıklama |
|---|---|
| http://localhost:5173 | Panel (EN/TR) |
| http://localhost:8800/api/v1/docs | Birleştirilmiş OpenAPI |
| http://localhost:13000 | Grafana |
| http://localhost:16686 | Jaeger izleri |
| http://localhost:19090 | Prometheus |

Giriş sayfası **demo yönetici bilgileriyle dolu açılır** (`admin@finflow.local`) – yalnızca *Giriş yap*'a basın
ya da tek tıkla başka bir demo rol seçin (kapatmak için `FRONTEND_DEMO_LOGIN=false`).
Demo girişleri (parola = `DEMO_USER_PASSWORD`, varsayılan `Demo!Pass2026`): müşteriler `alice@`, `bob@`,
`carol@`, `deniz@`, `emre@finflow.local`; personel `admin@`, `operator@`, `analyst@`, `auditor@finflow.local`.

## Demo turu
1. **alice** olarak girin → panelde bakiyeler, son ödemeler ve raporlama servisinden gelen metrikler.
2. **Para Transferi** → Bob'un hesap numarasına 25.00 USD gönderin. Form `Idempotency-Key` değerini gösterir; detay
   sayfası durumu sorgular ve **yaşam döngüsünü** (durum yolu + servis bazlı saga kulvarları) çizer.
3. **analyst** olarak girin → *Dolandırıcılık İzleme* Carol'ın olağandışı büyük transferini listeler; *Manuel
   İnceleme*de kural sonuçlarını okuyun, isteğe bağlı yapay zekâ açıklaması üretin, onaylayın veya reddedin.
4. **operator** olarak girin → tamamlanmış bir ödemeyi ters çevirin; defter gezgini orijinal `PAY-` ve telafi edici
   `REV-` kaydını gösterir, bakiyeler geri gelir.
5. **admin** olarak girin → *Hata Simülasyonu* → `duplicate-request-timeout`, `concurrent-withdrawals`,
   `saga-failure`, `kafka-interruption` … senaryolarını çalıştırın; her çalışma iki dilli adım günlüğü ve otomatik
   doğrulama (tek transfer, dengeli defter, negatif bakiye yok) üretir.
6. *Mutabakat* → şimdi çalıştır; *Kafka Olay Gezgini* → bir ödemenin korelasyon kimliğiyle tüm komut ve olayları
   görün; *Servis Sağlığı* → sağlık, outbox birikimi ve tüketici gecikmesi.

## Finansal tutarlılık garantileri
* Her kayıtta ve genelde borç toplamı = alacak toplamı (veritabanı tetikleyicisi + mutabakat).
* Yevmiye kayıtları değiştirilemez; ters kayıtlar telafi kayıtlarıdır.
* Tekrarlanan istekler/mesajlar çift para hareketi oluşturamaz.
* Eşzamanlı isteklerle bakiye negatife düşemez (satır kilitleri + CHECK kısıtları).
* Tamamlanan her transfer geçerli bir defter kaydına sahiptir.

Ayrıntılar: [docs/failure-recovery.md](docs/failure-recovery.md) · Mimari kararlar (İngilizce + Türkçe özet):
[docs/adr/](docs/adr/README.md) · Güvenlik: [SECURITY.md](SECURITY.md) · API: [docs/api.md](docs/api.md) ·
Olaylar: [docs/events.md](docs/events.md) · Performans: [docs/benchmarks.md](docs/benchmarks.md).

## Testler
`make test` (tüm Python servisleri, gerçek PostgreSQL), `make frontend-test`, `make e2e` (çalışan sisteme uçtan uca
değişmez kontrolleri), `make load-100|500|1000` (Locust).

## Yol haritası
Çok para birimli transfer ve kur farkı kayıtları · Kafka transaction'ları ve şema kaydı · kiracı bazlı bölümleme ·
mTLS servis ağı ve Vault · CDC (Debezium) tabanlı outbox · CI'da gerçek ağ hatalarıyla kaos deneyleri · Helm şeması.

## Katkı ve lisans
[CONTRIBUTING.md](CONTRIBUTING.md) · [MIT Lisansı](LICENSE).
