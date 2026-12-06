<p align="center">
  <img src="docs/assets/logo.svg" width="88" alt="FinFlow logosu">
</p>

<h1 align="center">FinFlow – Dağıtık Bankacılık ve Ödeme Motoru</h1>

<p align="center">
  <b>Modern bir banka parayı gerçekte nasıl taşır? Sagalar, Kafka, çift taraflı defter ve dolandırıcılık puanlaması – hepsi tek bir panelde, gözünüzün önünde.</b><br>
  🇬🇧 <a href="README.md">English README</a>
</p>

<p align="center">
  <img alt="Lisans: MIT" src="https://img.shields.io/badge/lisans-MIT-0c1311">
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-0c1311">
  <img alt="Django + FastAPI" src="https://img.shields.io/badge/Django%20%2B%20FastAPI-mikroservis-0c1311">
  <img alt="Apache Kafka" src="https://img.shields.io/badge/Apache%20Kafka-saga%20%2B%20outbox-0c1311">
  <img alt="React + TypeScript" src="https://img.shields.io/badge/React%20%2B%20TypeScript-panel-10b981">
  <img alt="TR / EN" src="https://img.shields.io/badge/aray%C3%BCz-T%C3%BCrk%C3%A7e%20%7C%20English-10b981">
</p>

<p align="center">
  <img src="docs/gifs/01-login-dashboard.gif" width="100%" alt="FinFlow: tek tıkla demo girişi ve canlı platform görünümü">
</p>

> ⚠️ **Eğitim amaçlı simülasyon.** FinFlow gerçek para işlemez, gerçek banka hesaplarına bağlanmaz ve yalnızca
> sentetik veri kullanır. Herhangi bir yasal uyumluluk veya PCI DSS sertifikası iddiası yoktur. Dolandırıcılık
> modeli eğitim amaçlı bir gösterimdir; doğrulanmış bir üretim sistemi değildir.

> Not: GIF'lerdeki arayüz İngilizce kaydedilmiştir; arayüzün tamamı Türkçe de kullanılabilir (bkz. bölüm 15).

---

## İçindekiler
1. [FinFlow nedir?](#finflow-nedir)
2. [Hızlı başlangıç (2 dakika)](#hızlı-başlangıç)
3. [Ürün turu – her ekran açıklamalı](#ürün-turu)
4. [Mimari](#mimari)
5. [Temel kavramlar, sade dille](#temel-kavramlar-sade-dille)
6. [Finansal tutarlılık garantileri](#finansal-tutarlılık-garantileri)
7. [API, olaylar ve güvenlik](#api-olaylar-ve-güvenlik)
8. [Testler, doğrulama ve performans](#testler-doğrulama-ve-performans)
9. [Depo yapısı, yol haritası, katkı](#depo-yapısı)

---

## FinFlow nedir?
Bir bankacılık uygulamasında **Gönder**'e bastığınızda, para karşı tarafa ulaşmadan önce pek çok şey olur: istek
iki kez çalıştırılmamalıdır, hesaplar doğrulanır, bir dolandırıcılık motoru ödemeyi puanlar, para rezerve edilir,
defter dengeli bir çift taraflı kayıtla güncellenir ve yolun yarısında *herhangi bir* adım başarısız olursa sistem
önceki adımları geri almak zorundadır. Gerçek bankalar bunu, birbirleriyle mesajlarla konuşan birçok bağımsız
servis üzerinde yapar.

**FinFlow bu mekanizmayı uçtan uca yeniden kurar ve her adımı görünür kılar.** Dokuz Python mikroservisi, Apache
Kafka, PostgreSQL, Redis, Celery ve bir React panelinden oluşan, açık kaynaklı ve üretim odaklı bir simülasyondur.
Amacı; dağıtık sistem desenlerinin çalışmasını *izlemenizi*, hata laboratuvarında bilerek bozmanızı ve hiçbir
paranın kaybolmadığını ya da yoktan var olmadığını doğrulamanızı sağlamaktır.

| Alan | FinFlow neyi gösterir |
|---|---|
| **Defter** | Yalnızca eklenebilir çift taraflı yevmiye, veritabanı tetikleyicileriyle denge ve değişmezlik, telafi kayıtları, mizan |
| **Ödemeler** | Transfer, cüzdan transferi, simüle para yatırma/çekme, zamanlanmış transfer, iptal, ters kayıt, iade, zorunlu yaşam döngüsü durum makinesi |
| **Çok para birimi** | Tek kullanımlık kur teklifli dövizli transferler (marj, 60 sn fiyat garantisi), döviz pozisyon hesaplarıyla para birimi başına dengeli kayıtlar, marj geliri, gerçekleşmemiş kâr/zarara periyodik kur değerlemesi |
| **Idempotency** | İstemci ve işlem bazında `Idempotency-Key`, istek parmak izi, uyumsuzlukta `409`, veritabanı benzersiz anahtarıyla eşzamanlılık güvenliği |
| **Dağıtık işlemler** | Kafka üzerinde kalıcı durumlu orkestrasyonlu sagalar, zaman aşımı, idempotent yeniden gönderim, telafi, takılı saga tespiti |
| **Mesajlaşma** | Her serviste transactional outbox, Kafka transaction'ları (atomik outbox partileri, ofsetiyle birlikte commit edilen retry/DLQ taşımaları), inbox ile tekilleştirme, üstel geri çekilmeli retry topic'leri, ölü mektup kuyrukları (DLQ), uyumluluk kapılı şema kaydı, lag izleme |
| **Tutarlılık** | Satır kilitleri, CHECK kısıtları, benzersiz işlem kimlikleri – eşzamanlılık testleri çift harcama olmadığını kanıtlar |
| **Dolandırıcılık** | 7 davranışsal kural + sentetik veriyle eğitilmiş Isolation Forest, risk seviyeleri, manuel inceleme, isteğe bağlı LLM açıklaması |
| **Mutabakat** | 8 periyodik kontrol: defter ↔ hesap bakiyeleri, olay kaynaklı model ↔ hesap servisi, bekleyen ödemeler, takılı sagalar, outbox birikimi, süresi dolmuş rezervasyonlar … |
| **Güvenlik** | RS256 JWT + yenileme rotasyonu, OIDC tek oturum açma (Authorization Code + PKCE; yerelde Dex), servis bazlı politikalı ve rotasyonlu Vault gizli bilgileri, Kubernetes'te servisler arası mTLS (Linkerd), RBAC (5 rol) + nesne düzeyi yetkilendirme, hız sınırlama, denetim kaydı, veri maskeleme |
| **Gözlemlenebilirlik** | Korelasyon kimlikli yapılandırılmış JSON loglar, OpenTelemetry → Jaeger, Prometheus metrikleri, Grafana panosu, uyarı kuralları |
| **Hata laboratuvarı** | Otomatik doğrulamalı 11 senaryo (çökme, defter kesintisi, Kafka kesintisi, yinelenen mesaj, zaman aşımı, saga hatası …) |
| **Arayüz** | React + TypeScript + Tailwind + shadcn/ui, açık ve koyu tema, tamamen **Türkçe ve İngilizce** |

---

## Hızlı başlangıç
**Gereksinim:** konteynerler için ~8 GB belleğe sahip Docker. Başka hiçbir şey gerekmez – yerelde Python veya Node
kurmanıza gerek yok.
```bash
git clone <bu-depo> finflow-engine && cd finflow-engine
cp .env.example .env          # isteğe bağlı – varsayılanlar yerel demo için yeterlidir
docker compose up --build     # ilk derleme birkaç dakika sürer; sonrasında 2 dakikadan kısa sürede hazır
```
Ardından tek seferlik `seed` konteyneri **herkese açık API üzerinden** sentetik müşteriler, hesaplar, ödemeler ve
dolandırıcılık vakaları oluşturur; böylece paneli ilk açtığınızda veriler hazırdır.

| Adres | Ne var |
|---|---|
| **http://localhost:5173** | FinFlow paneli (Türkçe / İngilizce, açık / koyu tema) |
| http://localhost:8800/api/v1/docs | Tüm servislerin birleştirilmiş OpenAPI / Swagger arayüzü |
| http://localhost:13000 | Grafana (kullanıcı `admin`, parola = `GRAFANA_ADMIN_PASSWORD`, varsayılan `finflow-grafana-local`) |
| http://localhost:16686 | Jaeger dağıtık izleri |
| http://localhost:19090 | Prometheus |

### Demo hesapları
Giriş sayfası **demo yönetici bilgileriyle dolu açılır** – yalnızca **Giriş yap**'a basın. Formun üstündeki
düğmelerle tek tıkla başka bir role geçebilirsiniz. Tüm demo kullanıcıların parolası `DEMO_USER_PASSWORD`
değeridir (varsayılan `Demo!Pass2026`). Boş formla başlamak için `FRONTEND_DEMO_LOGIN=false` yapın.

| Rol | E-posta | Bu rol neler yapabilir |
|---|---|---|
| **Yönetici** | `admin@finflow.local` | Her şey: hata laboratuvarı, ayarlar, kullanıcı rolleri, mutabakat incelemesi, ters kayıt |
| **Operatör** | `operator@finflow.local` | Tüm hesapları görme, hesap dondurma / kapatma, ödeme ters çevirme, olay gezgini, servis sağlığı |
| **Dolandırıcılık analisti** | `analyst@finflow.local` | Dolandırıcılık izleme ve manuel inceleme (bekletilen ödemeleri onaylama / reddetme) |
| **Denetçi** | `auditor@finflow.local` | Denetim kaydı dahil her şeye salt okunur erişim |
| **Müşteri** | `alice@`, `bob@`, `carol@`, `deniz@`, `emre@finflow.local` | Kendi hesapları, cüzdanlar, transferler, iadeler, bildirimler |

Ana makine portları diğer yerel ortamlarla çakışmayacak şekilde seçildi: gateway 8800, servisler 8801–8808, arayüz
5173, PostgreSQL 15432, Redis 16379, Kafka 19094, şema kaydı 18081, Dex (SSO) 15556, Grafana 13000. SSO demo
kullanıcıları (parola `Demo!Pass2026`): `sso.customer@`, `sso.admin@`, `alice@finflow.local` – giriş sayfasında
*Dex ile giriş yap*.

---

## Ürün turu
Aşağıdaki her GIF, tohumlanmış sentetik verilerle çalışan `docker compose` ortamında kaydedildi – hiçbir şey taklit
(mock) değildir. Her bölüm **ne gördüğünüzü**, **arka planda ne olduğunu** ve **kendiniz nasıl deneyeceğinizi**
anlatır.

### 1. Tek tıkla giriş ve platform genel görünümü
<img src="docs/gifs/01-login-dashboard.gif" width="100%" alt="Demo girişi ve platform genel görünümü">

**Ne görüyorsunuz:** giriş formu demo yönetici bilgileriyle zaten doludur; altındaki *Sign in with Dex*, OpenID
Connect ile tek oturum açmadır (ADR-0012). Giriş yaptıktan sonra *Hareketteki para*
haritası, seçili zaman aralığında kaç ödemenin başlatıldığını, dolandırıcılık incelemesine düştüğünü, hesap
servisinde işlemde olduğunu ve defterde kesinleştiğini; ayrıca başarısız / telafi edilen kolu gösterir. Altında:
para birimi bazında toplam hacim, başarı oranı, ortalama uçtan uca süre, işlem hızı ve Kafka gecikmesi.

**Arka planda:** giriş, API gateway üzerinden identity servisine gider; servis RS256 imzalı bir JWT üretir
(15 dakikalık erişim token'ı, her kullanımda yenilenen 7 günlük yenileme token'ı). Paneldeki her sayı **reporting
servisinden** gelir; bu servis diğer tüm servislerin Kafka olaylarını tüketerek kendi okuma modelini kurar ve başka
bir servisin veritabanını asla okumaz.

**Deneyin:** zaman aralığını değiştirin (1 sa / 24 sa / 7 gün / 30 gün) ya da haritadaki bir aşamaya tıklayıp ilgili
listeye geçin.

### 2. Hesaplar ve cüzdanlar
<img src="docs/gifs/11-accounts-wallets.gif" width="100%" alt="Hesap listesi, hesap detayı ve cüzdanlar">

**Ne görüyorsunuz:** bir müşterinin vadesiz, birikim ve cüzdan hesapları; *kullanılabilir*, *rezerve* ve *toplam*
bakiyeleriyle. *Hesap aç* penceresi **şirketi** sorar: hesabın defterini tutan grup şirketi (ADR-0015). Hesap
detayı, operasyonel bakiyenin yanında **defter bakiyesini**, tüm bakiye hareketlerini ve hesabın olay akışından
katlanan, geçmişe dönük sorgulanabilen **olay kaynaklı bakiyeyi** gösterir (ADR-0010). *Cüzdanlar* sayfası hesap
numarasıyla anında cüzdandan cüzdana transfer sunar.

**Arka planda:** hesap servisi operasyonel bakiyelerin ve **rezervasyonların** (işlemdeki ödemeler için bekletilen
para) sahibidir. Finansal doğruluğun kaynağı defter servisidir; mutabakat işi ikisinin uyumlu olduğunu sürekli
kontrol eder. Hesap açmak `account.created` olayını yayınlar; defter ve ödeme servisleri bu olayla kendi
projeksiyonlarını oluşturur.

**Deneyin:** `alice` olarak girin, *Hesaplar* → bir hesap → *Bakiye hareketleri*.

### 3. Para göndermek – canlı, idempotent bir transfer
<img src="docs/gifs/02-transfer-flow.gif" width="100%" alt="COMPLETED olana kadar müşteri transferi">

**Ne görüyorsunuz:** Alice ana hesabından birikim hesabına 125,00 USD aktarır. Form üretilen **Idempotency-Key**
değerini gösterir; gönderdikten sonra ödeme sayfası `CREATED → VALIDATING → FRAUD_CHECK → FUNDS_RESERVED →
PROCESSING → COMPLETED` adımlarını durum zaman çizelgesi ve yaşam döngüsü diyagramıyla canlı olarak günceller.

**Arka planda:**
1. Ödeme servisi idempotency kaydını, ödemeyi ve bir outbox mesajını **tek bir veritabanı işleminde** kaydeder ve
   hemen `202 Accepted` döner.
2. Outbox aktarıcısı `payment.requested` olayını Kafka'ya yayınlar; **orkestratör** bir saga başlatır.
3. Saga komutlar gönderip yanıtları bekler: hesapları doğrula → dolandırıcılık kontrolü → fonu rezerve et →
   dengeli defter kaydı oluştur → fonu tahsil et → ödemeyi tamamlandı olarak işaretle → bildir.
4. *Gönder*'e iki kez basmak (ya da ağın isteği tekrarlaması) `Idempotent-Replayed: true` başlığıyla **aynı**
   ödemeyi döndürür – para asla iki kez hareket etmez.

**Deneyin:** aynı transferi hızlıca iki kez gönderin ya da API'yi aynı `Idempotency-Key` ve farklı bir tutarla
çağırın → `409 IDEMPOTENCY_KEY_REUSED`.

### 3b. Canlı kur teklifiyle dövizli transfer
<img src="docs/gifs/21-fx-transfer.gif" width="100%" alt="Kur teklifli dövizli transfer">

**Ne görüyorsunuz:** Alice, USD hesabından Emre'nin EUR hesabına ödeme yapar. Hedef hesabın para birimi farklı
olduğu anda form ödeme servisinden bir **teklif** ister: müşteri kuru, alıcıya geçecek tutar, orta kur, marj ve
fiyatın ne kadar süre garanti edildiği (60 sn, sonra *Teklifi yenile*). Tamamlanan ödeme, alıcıya geçen tutarı ve
kuru gösterir.

**Arka planda:** teklif saklanır ve **tek kullanımlıktır** – transfer `fx_quote_id`'yi, aynı tutar ve para
birimlerini taşımalı ve teklifin süresi dolmamış olmalıdır (`FX_QUOTE_REQUIRED / INVALID / EXPIRED`). Saga USD
tutarını rezerve eder, **her para biriminde ayrı dengelenen** tek bir yevmiye kaydı atar – USD: müşteri ↔
`SYSTEM:FX:USD`; EUR: orta kurdan `SYSTEM:FX:EUR` ↔ müşteri + `SYSTEM:FX_REVENUE:EUR` (marj) – ve tahsil işlemi
çevrilmiş EUR tutarını yatırır. Ters kayıt iki para biriminde de asıl tutarları birebir geri verir; dövizli
transferlerin iadesi reddedilir.

<img src="docs/gifs/22-fx-revaluation.gif" width="100%" alt="Kur değişikliği ve değerleme">

**Kur değerlemesi:** *Yönetici ayarları → Döviz kurları* ekranında yönetici EUR kurunu değiştirip değerlemeyi
çalıştırır. Bankanın döviz pozisyonları yeni kurlarla USD'ye çevrilir ve değişim gerçekleşmemiş kâr/zarar olarak
kaydedilir (`SYSTEM:FX_REVAL:USD` ↔ `SYSTEM:FX_PNL:USD`); çalıştırmalar yalnızca eklenir ve her 15 dakikada bir de
otomatik yapılır.

### 4. Ödeme yaşam döngüsü ve saga kulvarları
<img src="docs/gifs/03-payment-lifecycle.gif" width="100%" alt="Yaşam döngüsü durum makinesi ve saga kulvarları">

**Ne görüyorsunuz:** ödemenin izlediği yolun vurgulandığı tam durum makinesi, izlemediği olası geçişler (iptal,
başarısızlık, ters kayıt) ve **saga kulvarları**: her servis için bir kulvar, her komut / yanıt için süresiyle bir
blok.

**Arka planda:** geçersiz geçişler ödeme servisi tarafından reddedilir (ör. `COMPLETED → PROCESSING` imkânsızdır).
Orkestratör her saga adımını kalıcı olarak saklar; çökme sonrası tam kaldığı yerden devam eder. Yanıtlar
`(saga_id, step)` ile eşleştirilir, yinelenenler yok sayılır.

**Deneyin:** *Ödeme yaşam döngüsü* → son ödemelerden birini seçin ya da herhangi bir ödemede *Yaşam döngüsü
görünümü*'ne basın.

### 5. Filtreli ve dışa aktarılabilir işlem geçmişi
<img src="docs/gifs/12-transaction-history.gif" width="100%" alt="İşlem geçmişi filtreleri ve CSV/PDF dışa aktarma">

**Ne görüyorsunuz:** tüm ödemeler; duruma, türe, hesaba ve tarih aralığına göre filtrelenebilir, sıralanabilir ve
**CSV veya PDF** olarak dışa aktarılabilir.

**Arka planda:** listeler ödeme servisinden sunucu taraflı sayfalamayla gelir; dışa aktarmaları reporting servisi
(Celery) üretir. Müşteriler yalnızca kendi ödemelerini görür – nesne düzeyi yetkilendirme başka her şey için `404`
döner; böylece diğer müşterilerin verisinin varlığı bile sızmaz.

### 6. Ters kayıt ve iade – telafi edilir, asla düzenlenmez
<img src="docs/gifs/13-reversal.gif" width="100%" alt="Operatör tamamlanmış bir ödemeyi ters çevirir">

**Ne görüyorsunuz:** bir operatör tamamlanmış 42,00 USD'lik bir transferi gerekçe yazarak ters çevirir. Durum önce
`REVERSING`, ardından `REVERSED` olur; defter bölümünde artık orijinal `PAY-` kaydı **ve** telafi edici `REV-` kaydı
birlikte görünür.

**Arka planda:** defter kayıtları **değiştirilemez** (veritabanı tetikleyicileri `UPDATE` / `DELETE`'i engeller).
Ters kayıt geçmişi asla düzenlemez – `reverses_entry_id` ile bağlı, yeni ve ters yönlü bir kayıt atar (bu alan
benzersizdir; bir ödeme yalnızca bir kez ters çevrilebilir). İadeler, kalan iade edilebilir tutarla sınırlı ayrı
`REFUND` ödemeleridir.

**Deneyin:** `operator` olarak girin, tamamlanmış bir ödeme açın → *Ters kayıt*. Bir ödemenin alıcısı olarak
*İade et* ile kısmi iade yapın; kalandan fazlasını istemek `422` döner.

### 7. Çift taraflı defter gezgini
<img src="docs/gifs/04-ledger-explorer.gif" width="100%" alt="Canlı mizanlı defter gezgini">

**Ne görüyorsunuz:** değiştirilemez yevmiye (her kayıt borç ve alacak satırlarına açılır), defter hesapları ve para
birimi bazında borç toplamı = alacak toplamı olduğunu gösteren canlı **mizan**.

**Arka planda:** ertelenmiş bir kısıt tetikleyicisi, borç ve alacağı eşit olmayan hiçbir kaydın işlenmesine izin
vermez; `UNIQUE(reference)` kayıt atmayı idempotent yapar. Müşteri hesapları bankanın alacak bakiyeli
yükümlülükleri, `SYSTEM:CASH` hesapları ise borç bakiyeli varlıklarıdır – gerçek bankaların kullandığı modelin
aynısı.

**Parçalı defterler (ADR-0015):** her hesap grubun bir şirketine (`finflow`, `acme`) aittir ve her şirketin defteri
kendi veritabanında tutulur. Şirketler arası transfer, parça başına bir kayıt olarak işlenir; her parça kendi içinde
dengededir ve parçalar birbirini aynalayan `SYSTEM:INTERSHARD` takas hesaplarıyla bağlanır. Gezgin her kayıtta parça
rozetini, mizanın altında da parça ve takas durumunu gösterir.

### 8. Dolandırıcılık izleme ve manuel inceleme
<img src="docs/gifs/05-fraud-review.gif" width="100%" alt="Dolandırıcılık izleme ve manuel inceleme">

**Ne görüyorsunuz:** risk dağılımı, kararlar, açık uyarılar ve anomali modeli sürümü. Bir analist bir uyarıyı açar:
0–100 arası risk puanı, katkısıyla birlikte her **kural isabeti** (Türkçe ve İngilizce), Isolation Forest anomali
puanı ve yapılandırılmış açıklama – ardından **onaylar** ya da **reddeder**.

**Arka planda:** 7 davranışsal kural (`LARGE_AMOUNT`, `VELOCITY`, `UNUSUAL_FREQUENCY`, `NEW_ACCOUNT`,
`NEW_BENEFICIARY`, `REPEATED_FAILURES`, `SPENDING_PATTERN_CHANGE`) sentetik veriyle eğitilmiş bir Isolation Forest
ile birleştirilir. `REVIEW` kararı sagayı `AWAITING_REVIEW` durumunda **bekletir**; analistin kararı
`fraud.reviewed` olarak yayınlanır ve saga devam eder ya da başarısız olur. İsteğe bağlı bir LLM vakayı
betimleyebilir, ancak puanları, kararları veya bakiyeleri asla etkilemez.

**Deneyin:** `analyst` olarak girin → *Dolandırıcılık izleme* → durumu *Açık* olan bir uyarı.

### 9. Mutabakat
<img src="docs/gifs/09-reconciliation.gif" width="100%" alt="Mutabakat raporu çalıştırma">

**Ne görüyorsunuz:** süre, durum ve **8 kontrolden** kaçının geçtiğiyle mutabakat raporları; her rapor
uyuşmazlıklarını önem derecesi, beklenen ve gerçekleşen değerlerle listeler, uyuşmazlıklar onaylanabilir veya
çözüldü olarak işaretlenebilir.

**Arka planda:** kontroller şunlardır: `trial_balance`, `account_vs_ledger`, `completed_without_ledger`,
`pending_payments`, `stuck_sagas`, `outbox_backlog`, `expired_reservations` ve `event_sourced_balances` (olay
kaynaklı hesap modeli hesap servisine eşit olmalı). Uyuşmazlıklar **raporlanır, asla
otomatik düzeltilmez** – parayı sessizce "düzeltmek" bir bankanın kesinlikle yapmaması gereken şeydir.

**Deneyin:** *Mutabakat* → *Şimdi çalıştır* (ayrıca her 5 dakikada bir otomatik çalışır).

### 10. Kafka olay gezgini
<img src="docs/gifs/07-kafka-events.gif" width="100%" alt="DLQ konuları dahil Kafka olay gezgini">

**Ne görüyorsunuz:** reporting servisinin yansıttığı tüm komut ve olaylar; konu (topic), bölüm, ofset, üretici ve
anahtarla birlikte. Retry ve **ölü mektup (DLQ)** konuları en üstte listelenir. `payment.completed` ile filtrelenip
bir satır açıldığında sürümlü ham zarf ve yayımlandığı **kayıtlı şema** görünür (ADR-0009).

**Arka planda:** 35 konu üzerinde 40 sürümlü olay / komut türü. Her zarf `event_id`, `schema_version`,
`correlation_id` ve `causation_id` taşır; böylece bütün bir saga tek bir korelasyon kimliğiyle izlenebilir. Başarısız
mesajlar önce üstel geri çekilmeyle `retry.<grup>` konusuna, sonunda `dlq.<grup>` konusuna gider.

**Deneyin:** bir ödemenin korelasyon kimliğini *Correlation ID* filtresine yapıştırın ve tüm konuşmasını görün.

### 11. Servis sağlığı
<img src="docs/gifs/06-service-health.gif" width="100%" alt="Devre kesiciler ve outbox ile servis sağlığı">

**Ne görüyorsunuz:** her servisin gecikmesi ve **devre kesici** durumu, Redis ve Kafka sağlığı, servis bazında
transactional outbox birikimi ve grup bazında Kafka tüketici gecikmesi.

**Arka planda:** gateway her servisin `/health/ready` uç noktasını yoklar; servisler Prometheus metriklerini
`/metrics` üzerinden sunar; tüketici gecikmesi `kafka-exporter`'dan gelir. Sayfa her 10 saniyede kendini yeniler.

### 12. Hata simülasyon laboratuvarı
<img src="docs/gifs/08-failure-simulation.gif" width="100%" alt="Hata laboratuvarı: zaman aşımı sonrası tekrar istek">

**Ne görüyorsunuz:** her biri iki dilli açıklamaya sahip 11 senaryo. *Zaman aşımı sonrası tekrar istek* senaryosu
canlı bir adım günlüğü yazar ve otomatik bir **doğrulamayla** biter: yalnızca bir transfer gerçekleşti, defter
dengeli, hiçbir bakiye negatife düşmedi. (GIF 2× hızdadır.)

**Arka planda:** hatalar, servislerin çalışma anında kontrol ettiği Redis anahtarlarıyla
(`chaos:<servis>:<hata>`) enjekte edilir – gecikme, çökme, erişilemezlik, mükerrer yayın, geciken teslimat.
Senaryolar: `duplicate-request-timeout`, `payment-service-crash`, `ledger-outage`, `kafka-interruption`,
`duplicate-events`, `delayed-delivery`, `fraud-rejection`, `concurrent-withdrawals`, `saga-failure`,
`notification-failure`, `network-timeout`.

**Deneyin:** `admin` olarak girin → *Hata simülasyonu* → *Senaryoyu çalıştır*. *Aktif hatalar* bölümünden tek tek
hataları süreli (TTL) olarak da ayarlayabilirsiniz.

### 13. Bildirimler ve denetim kaydı
<img src="docs/gifs/15-notifications-audit.gif" width="100%" alt="Bildirimler ve denetim kaydı">

**Ne görüyorsunuz:** müşterinin bildirim zili ve bildirim merkezi (uygulama içi ve simüle e-posta, okundu /
okunmadı), ardından **denetim kaydını** inceleyen bir denetçi: kim, hangi kaynakta, hangi IP'den, ne yaptı ve sonuç
ne oldu.

**Arka planda:** bildirim servisi ödeme olaylarına tepki verir. Her servisteki güvenlikle ilgili işlemler (giriş,
token yenileme, transfer, ters kayıt, rol değişikliği, hata enjeksiyonu …) `audit.recorded` olarak yayınlanıp
merkezi olarak saklanır; hassas değerler maskelenir.

### 14. Yönetici ayarları
<img src="docs/gifs/16-admin-settings.gif" width="100%" alt="Yönetici ayarları: kullanıcılar, roller ve dolandırıcılık eşikleri">

**Ne görüyorsunuz:** kullanıcı ve rol yönetimi (personel kullanıcısı oluşturma, rol değiştirme, hesabı pasifleştirme)
ve dolandırıcılık eşikleri (orta / yüksek / kritik puan, büyük tutar sınırı, hız penceresi, LLM açıklamaları açık /
kapalı).

**Arka planda:** rolleri ve ayarları yalnızca `ADMIN` değiştirebilir; bir yönetici kendi hesabını değiştiremez.
Eşik değişiklikleri bir sonraki değerlendirmeden itibaren geçerlidir ve denetim kaydına yazılır.

### 15. Komut paleti, Türkçe arayüz ve koyu tema
<img src="docs/gifs/14-command-palette.gif" width="100%" alt="Komut paleti">
<img src="docs/gifs/10-turkish-dark-mode.gif" width="100%" alt="Türkçe arayüz ve koyu tema">

**Ne görüyorsunuz:** <kbd>⌘</kbd>/<kbd>Ctrl</kbd> + <kbd>K</kbd> ile herhangi bir sayfaya veya işleme (tema
değiştirme, dil değiştirme, çıkış) atlanır. Arayüzdeki her metin **Türkçe ve İngilizce** olarak mevcuttur; tema
sistemi izler ya da açık / koyu olarak sabitlenebilir.

### 16. Kendi kendine kayıt
<img src="docs/gifs/17-register.gif" width="100%" alt="Yeni müşteri kaydı">

**Ne görüyorsunuz:** yeni bir müşteri, canlı parola kuralı listesiyle kayıt olur ve kendi boş paneline ulaşır.
Kendi kendine kayıt her zaman `CUSTOMER` (müşteri) oluşturur; personel hesaplarını yönetici açar.

### 17. Gözlemlenebilirlik – Grafana, Jaeger ve API dokümantasyonu
<img src="docs/gifs/18-grafana.gif" width="100%" alt="Grafana platform panosu">

**Grafana** (http://localhost:13000): hazır gelen *FinFlow – Platform Genel Bakış* panosu – istek hızı, hata oranı,
gecikme yüzdelikleri, Kafka tüketici gecikmesi, outbox birikimi, saga sonuçları ve devre kesici durumu; veriler
Prometheus'tan gelir.

<img src="docs/gifs/19-jaeger-trace.gif" width="100%" alt="Jaeger iz şelalesi">

**Jaeger** (http://localhost:16686): HTTP çağrılarının OpenTelemetry izleri – burada gateway'den bir arka uç
servisine giden bir istek, tüm alt adımları (span) ve süreleriyle. Bir saganın asenkron Kafka adımları ise
`correlation_id` ile birbirine bağlanır; bunu Kafka olay gezgininde izleyebilirsiniz.

<img src="docs/gifs/20-api-docs.gif" width="100%" alt="Birleştirilmiş Swagger arayüzü">

**API dokümantasyonu** (http://localhost:8800/api/v1/docs): gateway, dokuz servisin OpenAPI belgelerini istek ve
yanıt şemalarıyla tek bir Swagger arayüzünde birleştirir.

---

## Mimari
```mermaid
flowchart LR
  U([Müşteriler ve personel]) --> FE[Arayüz<br/>React + TS]
  FE --> GW[API Gateway<br/>FastAPI]
  GW --> ID[Identity<br/>Django/DRF]
  GW --> AC[Account<br/>Django/DRF]
  GW --> PA[Payment<br/>FastAPI + Celery]
  GW --> OR[Orchestrator<br/>FastAPI]
  GW --> LE[Ledger<br/>FastAPI]
  GW --> FR[Fraud<br/>FastAPI + sklearn]
  GW --> NO[Notification<br/>FastAPI]
  GW --> RE[Reporting<br/>Django/DRF + Celery]
  PA & OR & AC & LE & FR & NO & RE & ID <-->|komutlar ve olaylar<br/>outbox / inbox| K[(Apache Kafka)]
  ID --- D1[(identity db)]
  AC --- D2[(account db)]
  PA --- D3[(payment db)]
  OR --- D4[(orchestrator db)]
  LE --- D5[(ledger db)]
  FR --- D6[(fraud db)]
  NO --- D7[(notification db)]
  RE --- D8[(reporting db)]
```
Her servis kendi veritabanına (ayrı bir PostgreSQL veritabanı **ve** rol) sahiptir; hiçbir servis başka bir
servisin verisini okumaz – servisler yalnızca Kafka mesajları ve kimliği doğrulanmış birkaç dahili HTTP çağrısıyla
iş birliği yapar.

| Servis | Teknoloji | Sorumluluk |
|---|---|---|
| API Gateway | FastAPI | Yönlendirme, JWT ön doğrulama, hız sınırlama, devre kesiciler, sağlık, hata laboratuvarı API'si |
| Identity | Django + DRF | Kayıt, giriş, JWT üretimi (RS256 + JWKS), roller, denetim kaydı, yönetici ayarları |
| Account | Django + DRF | Hesaplar, operasyonel bakiyeler, fon rezervasyonları (çift harcama koruması) |
| Payment | FastAPI + Celery | Ödeme API'si, idempotency, yaşam döngüsü durum makinesi, zamanlanmış transferler |
| Orchestrator | FastAPI | Saga orkestrasyonu, zaman aşımları, telafi, kurtarma |
| Ledger | FastAPI | Çift taraflı yevmiye – finansal doğruluğun kaynağı |
| Fraud | FastAPI + scikit-learn | Kurallar + Isolation Forest, manuel inceleme, açıklamalar |
| Notification | FastAPI | Uygulama içi ve simüle e-posta bildirimleri |
| Reporting | Django + DRF + Celery | Pano metrikleri, raporlar, CSV/PDF, mutabakat, Kafka olay gezgini |

Ayrıntılar: [ARCHITECTURE.md](ARCHITECTURE.md) · Gereksinimler: [REQUIREMENTS.md](REQUIREMENTS.md) ·
Görevler ve kararlar: [TASKS.md](TASKS.md).

### Ödeme akışı
```mermaid
sequenceDiagram
  autonumber
  participant C as İstemci
  participant P as Payment
  participant O as Orchestrator
  participant A as Account
  participant F as Fraud
  participant L as Ledger
  C->>P: POST /payments/transfers + Idempotency-Key
  P->>P: işlem{idempotency kaydı, ödeme CREATED, outbox}
  P-->>C: 202 Accepted (GET /payments/{id} ile sorgula)
  P--)O: payment.requested
  O--)A: account.validate_payment → account.validated
  O--)F: fraud.evaluate_payment → fraud.checked
  O--)A: account.reserve_funds → funds.reserved
  O--)L: ledger.post_entry → ledger.posted (atomik, dengeli)
  O--)A: account.capture_funds → funds.captured
  O--)P: payment.transition_status(COMPLETED)
```

### Saga ve telafi
```mermaid
stateDiagram-v2
  [*] --> Dogrula
  Dogrula --> DolandiricilikKontrolu: account.validated
  Dogrula --> Basarisiz: validation_failed
  DolandiricilikKontrolu --> Rezerve: APPROVE
  DolandiricilikKontrolu --> IncelemeBekliyor: REVIEW
  IncelemeBekliyor --> Rezerve: analist APPROVE
  IncelemeBekliyor --> Basarisiz: analist REJECT
  DolandiricilikKontrolu --> Basarisiz: REJECT
  Rezerve --> DefterKaydi: funds.reserved
  Rezerve --> Basarisiz: reservation_failed
  DefterKaydi --> Tahsil: ledger.posted
  DefterKaydi --> Serbest: posting_failed
  Tahsil --> Tamamlandi: funds.captured
  Tahsil --> TersKayit: capture_failed
  TersKayit --> Serbest: ters kayıt atıldı
  Serbest --> Basarisiz: funds.released
  Tamamlandi --> [*]
  Basarisiz --> [*]
```

### Veri modeli (sadeleştirilmiş)
```mermaid
erDiagram
  ACCOUNT ||--o{ FUNDS_RESERVATION : "rezerve eder"
  ACCOUNT ||--o{ BALANCE_MOVEMENT : "kaydeder"
  PAYMENT ||--o{ PAYMENT_STATUS_HISTORY : "izler"
  SAGA ||--o{ SAGA_STEP : "günlükler"
  JOURNAL_ENTRY ||--|{ JOURNAL_LINE : "dengeli satırlar"
  LEDGER_ACCOUNT ||--o{ JOURNAL_LINE : "kayıt alır"
  JOURNAL_ENTRY |o--o| JOURNAL_ENTRY : "ters çevirir"
  FRAUD_ASSESSMENT ||--o| FRAUD_ALERT : "uyarı üretir"
```

---

## Temel kavramlar, sade dille
| Kavram | Tek cümlede | Nerede görülür |
|---|---|---|
| **Çift taraflı defter** | Her hareket iki kez kaydedilir – bir borç ve ona eşit bir alacak – böylece defter her zaman dengede kalır ve hatalar görünür olur. | Defter gezgini, mizan |
| **Idempotency anahtarı** | Her isteğe özgü bir anahtar, sunucunun tekrarı tanıyıp parayı yeniden taşımak yerine ilk sonucu döndürmesini sağlar. | Transfer formu, hata laboratuvarı |
| **Saga** | Servisler arasına bölünmüş uzun bir iş işlemi; bir adım başarısız olursa önceki adımlar telafi işlemleriyle geri alınır. | Yaşam döngüsü görünümü, kulvarlar |
| **Transactional outbox** | İş değişikliği ve onu duyuran mesaj aynı veritabanı işleminde kaydedilir; böylece bir çökme olayı asla kaybettiremez veya uyduramaz. | Servis sağlığı (outbox birikimi) |
| **Inbox / tekilleştirme** | Tüketiciler işledikleri olay kimliklerini hatırlar; yeniden teslim edilen bir mesajın etkisi olmaz. | Hata laboratuvarı: *duplicate-events* |
| **Rezervasyon** | Para önce bekletilir, sonra tahsil edilir; eşzamanlı ödemeler aynı bakiyeyi harcayamaz. | Hesap detayı (rezerve), *concurrent-withdrawals* |
| **Mutabakat** | Bağımsız bir iş sistemleri birbiriyle karşılaştırır ve her uyuşmazlığı raporlar. | Mutabakat |
| **Ölü mektup kuyruğu (DLQ)** | Sürekli başarısız olan mesajlar akışı tıkamak yerine incelenmek üzere kenara alınır. | Kafka olay gezgini |

---

## Finansal tutarlılık garantileri
Ayrıntılar [docs/failure-recovery.md](docs/failure-recovery.md) ve ADR'lerde:
* Her kayıtta ve genelde borç toplamı = alacak toplamı (veritabanı tetikleyicisi + mutabakat).
* Yevmiye kayıtları değiştirilemez; ters kayıtlar telafi kayıtlarıdır.
* Tekrarlanan istekler veya mesajlar mükerrer para hareketi oluşturamaz (idempotency anahtarları, benzersiz referanslar ve işlem kimlikleri, inbox).
* Eşzamanlı isteklerle bakiye negatife düşemez (satır kilitleri + CHECK kısıtları) – eşzamanlılık testleriyle kanıtlanmıştır.
* Tamamlanan her transfer geçerli bir defter kaydına bağlıdır (mutabakatla doğrulanır).
* Parçalı defterde her parça kendi içinde dengededir ve şirketler arası takas aynalanır (mutabakat, ADR-0015).

**Mimari Karar Kayıtları (ADR)** – [docs/adr/](docs/adr/README.md): Kafka · çift taraflı defter · transactional
outbox · idempotency · Redis doğruluk kaynağı değildir · saga orkestrasyonu · tutarlılık sınırları · çift harcamanın
önlenmesi · Kafka transaction'ları + şema kaydı · CDC + olay kaynaklı model · Helm/operatörler · OIDC · Vault · mTLS ·
kiracı bazlı defter parçaları.

---

## API, olaylar ve güvenlik
**REST API** – `/api/v1` altında sürümlü; her servisin OpenAPI belgesi gateway'de birleştirilir. İstek/yanıt
örnekleri ve standart hata biçimiyle sözleşme: [docs/api.md](docs/api.md).
```bash
curl -X POST http://localhost:8800/api/v1/payments/transfers \
  -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: 6f1c2b7e-kira-2026-12" -H "Content-Type: application/json" \
  -d '{"source_account_id":"…","destination_account_id":"…","amount":"200.00","currency":"USD"}'
# 202 {"id":"…","status":"CREATED",…}; aynı çağrıyı tekrarlamak Idempotent-Replayed: true ile aynı ödemeyi döndürür
```
Para JSON'da her zaman ondalık bir **metin** olarak gönderilir (`"200.00"`); float değerler `400` ile reddedilir.

**Kafka olayları** – 35 konu üzerinde 40 sürümlü olay / komut türü; her birinde `event_id`, `event_type`,
`schema_version`, `occurred_at`, `correlation_id`, `causation_id`, `producer`, `key`, `payload` bulunur. Otomatik
üretilen başvuru: [docs/events.md](docs/events.md). Sıralama bölüm anahtarı (`payment_id`) bazında garanti edilir;
tüketiciler idempotenttir; hatalar önce `retry.<grup>`, sonra `dlq.<grup>` konusuna gider. Outbox partileri ve
retry/DLQ taşımaları Kafka transaction'larıdır (tüketiciler `read_committed` okur). Her olay tipi şema kaydında
kayıtlıdır (`http://localhost:18081`, subject `finflow.<olay>.v<n>`, `BACKWARD_TRANSITIVE`); anlık görüntüler
[contracts/schemas/](contracts/schemas) altındadır, `make schemas-check` ve CI uyumsuz değişikliği reddeder ([ADR-0009](docs/adr/0009-kafka-transactions-and-schema-registry.md)).

**Güvenlik** – [SECURITY.md](SECURITY.md): yenileme rotasyonlu RS256 JWT, nesne düzeyi yetkilendirmeli beş rol
(başka müşterilerin nesneleri için `403` yerine `404`), hız sınırlama, denetim izi, hassas alanların maskelenmesi,
ortam değişkenlerinden gizli bilgiler, Kubernetes NetworkPolicy'leri, root olmayan konteynerler.

| Yetki | Müşteri | Operatör | Analist | Denetçi | Yönetici |
|---|---|---|---|---|---|
| Kendi hesapları / ödemeleri | ✅ | – | – | – | – |
| Tüm hesapları görme | – | ✅ | ✅ | ✅ | ✅ |
| Ödeme ters çevirme | – | ✅ | – | – | ✅ |
| Dolandırıcılık incelemesi | – | okuma | ✅ | okuma | ✅ |
| Denetim kaydı | – | – | – | ✅ | ✅ |
| Olay gezgini, servis sağlığı | – | ✅ | – | ✅ | ✅ |
| Hata laboratuvarı, ayarlar, roller | – | – | – | – | ✅ |

---

## Testler, doğrulama ve performans
| Test grubu | Komut |
|---|---|
| Tüm Python servisleri (gerçek PostgreSQL) | `make test` |
| Tek bir servis | `make test-ledger` |
| Arayüz (lint, birim testleri, derleme) | `make frontend-test` |
| Çalışan sisteme karşı uçtan uca değişmez kontrolleri | `make e2e` |
| Gerçek ağ hataları (Toxiproxy: DB gecikmesi/kesintisi, askıda kalan HTTP bağımlılığı, bağlantı sıfırlama) | önce `make chaos-up`, sonra `make chaos-network` |
| Olay sözleşmeleri: anlık görüntüler güncel ve şema kaydında `HEAD` ile uyumlu | `make schemas-check` (`make schemas` yeniden üretir) |
| Relay'ler yerine CDC (Debezium): başlat, doğrula, geri dön | `make cdc-up`, `make cdc-check`, `make cdc-down` |
| Helm chart'ı: denetim + her profil Kubernetes ve CNPG/Strimzi şemalarına göre | `make helm-check` |
| Yerel Dex üzerinden tek oturum açma (gerçek giriş formu, tekrar kullanım, yanlış parola) | `make sso-check` |
| Vault'tan gizli bilgiler: başlat, yalıtımı doğrula, parolaları yenile, geri dön | `make vault-up`, `make vault-check`, `make vault-rotate`, `make vault-down` |
| Şirket başına defter parçaları: acme hesabı, şirketler arası transfer + ters kayıt, mutabakat | `make shard-check` |
| kind üzerinde üretim profili (CloudNativePG + Strimzi), ardından uçtan uca testler | `make k8s-kind`, `make k8s-kind-test`, `make k8s-kind-down` |
| Aynısı Linkerd ağıyla; vekil metriklerinden servisler arası mTLS kanıtı | `make k8s-kind-mesh`, `make k8s-kind-mtls` |
| Yük testleri (Locust) | `make load-100`, `make load-500`, `make load-1000` |

Kapsam: birim, entegrasyon, API, saga telafisi, outbox, yinelenen olaylar, idempotency, eşzamanlılık / çift harcama,
defter için Hypothesis özellik testleri, dolandırıcılık, yetkilendirme ve kurtarma testleri.

**Doğrulama durumu (2026-12-06)**
| Kontrol | Sonuç |
|---|---|
| Python test grupları (10 grup, gerçek PostgreSQL + Kafka + şema kaydı) | ~2.320 test geçiyor |
| Arayüz (lint, 108 birim testi, üretim derlemesi) | geçiyor |
| Boş durumdan `docker compose up --build` | tüm servisler 2 dakikadan kısa sürede sağlıklı, demo verisi yüklü |
| Uçtan uca değişmez kontrolleri (`make e2e`, dövizli dahil) | 39 / 39 |
| Toxiproxy üzerinden ağ kaosu (`make chaos-network`, CI'da her gece) | 14 / 14 |
| Debezium ile CDC yayını (`make cdc-check`) + CDC modunda e2e | 20 / 20 + 39 / 39 |
| İki defter parçası (`make shard-check`): şirketler arası transfer, ters kayıt, mutabakat DENGEDE | 12 / 12 |
| kind üzerinde Helm üretim profili: 8 CloudNativePG kümesi + Strimzi Kafka 4.3, üzerinden e2e | 39 / 39 |
| Hata senaryoları (`scripts/run_simulations.py`) | 11 / 11 |
| Yük testleri | bkz. [docs/benchmarks.md](docs/benchmarks.md) (100 kullanıcı: %0 hata, p95 16 ms) |
| Ödeme hattı (3.000 transferlik patlama) | servis başına 1 worker ile saniyede 39,6 tamamlanan transfer → `make up-scaled` ile 66,4 (+%68) |

Performans rakamları yalnızca belgelenen donanımda gerçekten ölçüldüyse yayınlanır – yöntem ve sonuçlar:
[docs/benchmarks.md](docs/benchmarks.md).

---

## Depo yapısı
```
libs/finflow-common   ortak kütüphane: para, olay sözleşmeleri, Kafka çalışma zamanı, outbox/inbox, yetki, gözlemlenebilirlik, kaos
services/             gateway, identity, account, payment, orchestrator, ledger, fraud, notification, reporting
frontend/             React paneli
infra/                postgres başlangıcı, prometheus, grafana, otel collector, toxiproxy, şema kaydı, kubernetes (kustomize)
deploy/helm/finflow   Helm chart'ı: geliştirme profili, CloudNativePG + Strimzi üretim profili, kind değerleri
contracts/schemas     her olayın JSON Schema anlık görüntüsü (şema kaydı)
loadtest/             Locust senaryoları, izleyici, sonuçlar
docs/                 api, olaylar, adr, hata kurtarma, performans, kurallar, gif'ler
scripts/              seed, uçtan uca kontroller, hata senaryoları, k8s üreteci
```

## Yol haritası
- [x] Kur teklifli çok para birimli transferler ve kur farkı kayıtları
- [x] Oku-işle-yaz tüketicileri için Kafka transaction'ları; şema kaydı (Karapace ile JSON Schema – Avro/Protobuf bilinçli olarak kullanılmadı, bkz. ADR-0009)
- [x] Kiracı bazlı bölümleme ve parçalanmış defterler: grup şirketi başına bir defter parçası, şirketler arası takas (ADR-0015)
- [x] mTLS servis ağı (Linkerd), Vault tabanlı gizli bilgiler, OIDC girişi (ADR-0012 – 0014)
- [x] Anlık görüntülü olay kaynaklı okuma modelleri; alternatif outbox aktarıcısı olarak CDC (Debezium) (ADR-0010)
- [x] CI'da gerçek ağ hatalarıyla (Toxiproxy) kaos deneyleri
- [x] Helm şeması ve Strimzi / CloudNativePG üretim profili, servis başına ayrı PostgreSQL (ADR-0011)

## Katkı ve lisans
Bkz. [CONTRIBUTING.md](CONTRIBUTING.md). [MIT Lisansı](LICENSE) ile yayınlanmıştır.
