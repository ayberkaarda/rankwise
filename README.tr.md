<div align="center">

# Rankwise

**Kaynak kod ve belgeler için, anahtar kelime aramasıyla vektör aramasını birleştiren ve yaptığı hesabı gösteren bir arama motoru: her sonuçta onu hangi tarafın, kaçıncı sırada bulduğunu ve oraya taşıyan toplamı görürsünüz. Kendi makinenizde, PostgreSQL ve CPU üzerinde çalışan küçük bir embedding modeliyle çalışır.**

[English](README.md) | Türkçe

[![CI](https://github.com/ayberkaarda/rankwise/actions/workflows/ci.yml/badge.svg)](https://github.com/ayberkaarda/rankwise/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

<img src="docs/images/app/01-search-hybrid.png" alt="Koyu temada Rankwise arama sayfası, hibrit modda add random jitter to the delay sorgusu: ilk sonuç Java'daki RetryPolicyBuilder.withJitter metodu; çubuğu 0,0164'lük anahtar kelime ve 0,0161'lik vektör parçasından oluşuyor, 0,0325'lik toplam açıkça yazılı ve kod alıntısında eşleşen kelimeler işaretli; sağdaki sıra haritası on sonucun anahtar kelime sırasını, birleşik sırasını ve vektör sırasını çizgilerle bağlıyor" width="900">

</div>

> **Yayın öncesi.** İçe alma, arama ve web uygulaması uçtan uca çalışıyor: Git depoları ve belgeler sözdizimine ve başlıklara göre parçalara ayrılıyor, vektörleri yerelde hesaplanıyor, anahtar kelimeyle, vektörle ya da ikisiyle birden aranıyor ve her sonuç sırasını açıklıyor. Etiketli 53 sorguluk deneyler stratejileri karşılaştırıyor; metrikler, trace'ler ve bir Grafana dashboard'u yığının ne yaptığını gösteriyor. Sonuçlar [Benchmark'lar](#benchmarklar), eksikler [Bilinen sınırlamalar](#bilinen-sınırlamalar) bölümünde.

**Göz atmaya değer:**

- **Sonuç, çıktığı gibi yayımlandı.** Varsayılan yöntem olan sıra birleştirme, demo derleminde yalın vektör aramasıyla ancak berabere kalıyor: nDCG@10 0,606'ya karşı 0,606. Daha iyi olduğu gösterilen tek varyant, %70 vektörlü ağırlıklı birleştirme. Varyantlar ilk çalıştırmadan önce sabitlendi ve her fark %95'lik aralığıyla veriliyor ([Benchmark'lar](#benchmarklar), [docs/benchmarks.md](docs/benchmarks.md)).
- **Her puan elle doğrulanabilir.** Yanıt her tarafın sırasını, ham puanını ve katkısını taşır; sayfa da toplamı açıkça yazar: `1/(60 + 8) + 1/(60 + 1) = 0.0147 + 0.0164 = 0.0311`. Çubuklar da aynı sayılardan çizilir ([Response](docs/search.md#response)).
- **Sıra birleştirmenin yapamadığı şey de yazılı.** Alışılmış 60 sabiti ve taraf başına 50 adayla, yalnızca bir tarafın bulduğu bir parça ne kadar iyi olursa olsun iki tarafın da bulduğu bir parçanın üstüne çıkamaz. Karar kaydı bunu hesabıyla gösterir; sayfada ağırlıklı birleştirmeye geçince fark görülür ([ADR-0001](docs/adr/0001-rank-based-fusion.md#one-sided-and-two-sided-hits)).
- **Vurgular, eşleşmeyi yapan ayrıştırıcıdan gelir.** İşaretlenen kelimelerin yerini tarayıcı tahmin etmez, PostgreSQL'in kendi metin ayrıştırıcısı ve sözlükleri bulur. Böylece `retrying` sorgusu `retries` kelimesini işaretler, bir ifade de yalnızca gerçekten geçtiği yerde işaretlenir ([Response](docs/search.md#response)).
- **Kod 50. satırdan değil, fonksiyon sınırından bölünür.** tree-sitter; Python, TypeScript, Go ve Java kodunu fonksiyonlara, metotlara ve tiplere ayırır. Her parça kaynaktaki tam satırlardan oluşur ve yeniden içe alındığında değişmeyen, `go-retry/backoff.go#WithJitter` gibi okunabilir bir anahtar taşır ([Chunk keys](docs/ingestion.md#chunk-keys), [ADR-0002](docs/adr/0002-syntax-aware-code-chunks.md)).
- **İndeks de kuyruk da PostgreSQL.** Tam metin, vektörler ve işler tek bir veritabanında durur. Bir worker, kaynağı `FOR UPDATE SKIP LOCKED` ile üstlenir, süreli bir hak (lease) alır ve her yazmada kendi token'ını belirtir. Böylece hakkını kaybetmiş bir worker daha yeni bir işin üzerine yazamaz; yeni parçalar da eskilerinin yerini tek bir transaction içinde alır ([Ingestion](docs/ARCHITECTURE.md#ingestion)).
- **Depolara güvenilmez.** Git yalnızca denetlenmiş genel adreslere bağlanır, yönlendirmeleri izlemez ve hiçbir dosyayı diske açmaz (checkout yapmaz). Her dosya, kimlik bilgisi taşımayan ayrı bir süreçte, süre sınırıyla ve Linux'ta bellek sınırıyla ayrıştırılır ([Untrusted input](docs/ARCHITECTURE.md#untrusted-input)).
- **Dış servis gerekmez.** Model, sürümü ve SHA-256 değeriyle sabitlenmiştir; imaj derlenirken indirilir, yüklenirken yeniden doğrulanır. Sonrasında internet yalnızca depo eklerken gerekir ([ADR-0003](docs/adr/0003-local-embeddings.md)).

## Demo

<img src="docs/images/app/demo.webp" alt="Rankwise kaydı: oturum açma sayfasına noktalarla gizlenmiş erişim anahtarı yapıştırılıyor, ardından stop retrying after a maximum number of attempts sorgusu yazılıyor ve hibrit modda yanıtlanıyor, bir sonuç sıra haritasında izleniyor, mod anahtar kelimeye, vektöre ve yeniden hibride geçiyor, ağırlıklı birleştirme sonuçların yerini değiştiriyor, denge vektör tarafına doğru sürükleniyor, yalnızca vektör aramasının bulduğu bir sonuç gösteriliyor; ardından bir deneyin karşılaştırma sayfası vektör aramasına göre farkları aralıklarıyla, sorgu türüne göre puanları ve sorgu sorgu kazanç ve kayıpları gösteriyor" width="900">

Kayıt, birlikte gelen demo derlemiyle çalışan gerçek uygulamayı gösterir. Oturum açıldıktan sonra aynı soru önce sıra birleştirmeyle, sonra tek tek iki tarafla, ardından ağırlıklı birleştirmeyle sıralanır ve sonuçlar yeni yerlerine kayar. `WithMaxTries` sonucunu yalnızca vektör tarafı bulur: sıra birleştirme onu ilk onun dışında bırakır, ağırlıklı birleştirme listeye sokar. Sondaki karşılaştırma sayfası, stratejilerin etiketli 53 sorgunun tamamında nasıl sonuç verdiğini gösterir.

## Özellikler

- **Üç arama modu.** PostgreSQL tam metin araması üzerinde `ts_rank_cd` ile anahtar kelime araması, pgvector ile vektör araması ve ikisini aynı anda çalıştıran hibrit arama ([docs/search.md](docs/search.md)).
- **Birleştirmenin iki yolu.** Yalnızca sıralara bakan karşılıklı sıra birleştirme (reciprocal rank fusion, RRF) ve puanları normalize eden, dengesi sürüklenerek ayarlanan ağırlıklı birleştirme.
- **Her sonuç için açıklama.** Her tarafın sırası, ham puanı ve katkısı, eşleşen terimler ve metindeki yerleri, bir de ne olduğunu söyleyen kısa bir cümle: "Vector only" ya da "Both sides agree" gibi.
- **Sıra haritası.** İlk on sonuç, anahtar kelime ve vektör sıralarına giden çizgilerle. Bir sonucun üzerine gelince onun çizgileri öne çıkar.
- **Sorgu sözdizimi.** `"bir ifade"` zorunludur, `-kelime` dışlanır, `OR` seçenekleri ayırır; düz kelimeler isteğe bağlıdır, yani eksik tek bir kelime sonuçları boşaltmaz. İfadeler ve dışlamalar vektör tarafı için de geçerlidir ([Query syntax](docs/search.md#query-syntax)).
- **Depolar ve belgeler.** Herkese açık Git depoları URL ile, Markdown, PDF ve metin dosyaları yüklenerek eklenir; hem sayfadan hem API'den ([docs/ingestion.md](docs/ingestion.md)).
- **Oturum açma.** Kurulumun tek bir erişim anahtarı vardır ve ilk başlatmada üretilir. Sayfa onun karşılığında bir oturum açar ve *Sign out* bu oturumu kapatır; betikler ise anahtarı başlık olarak gönderir ([Sign-in](docs/ARCHITECTURE.md#sign-in)).
- **Arka planda içe alma.** Ayrı bir worker indirir, ayrıştırır, vektörleri hesaplar ve kaydeder; kaynaklar sayfası ilerlemeyi gösterir. Zaten indekslenmiş bir commit yeniden gönderilirse baştan işlenmez.
- **Deneyler.** Mod, birleştirme, ağırlık, RRF sabiti ve aday sayısı için en fazla on iki varyant, etiketli bir sorgu kümesi üzerinde çalışır. Sayfa; nDCG, recall, MRR ve gecikmeyi, en iyi tekil moda göre farkı aralığıyla, sorgu türüne göre puanları ve her biri kendi aramasına bağlanan sorgu sorgu kazanç ve kayıpları gösterir ([Evaluation](docs/ARCHITECTURE.md#evaluation)).
- **Kendi sorgu kümeniz.** Sorguları ve doğru parçaların anahtarlarını içeren bir YAML dosyası `rankwise load-golden` ile denetlenip yüklenir. Komut kaynak kimliğini, adresini veya benzersiz adını kabul eder ve seçilen kaynağı yazdırır ([Your own queries](docs/benchmarks.md#your-own-queries)).
- **Aşama başına süre.** Her yanıt; embedding'in, iki aramanın, birleştirmenin ve açıklamanın sunucuda ne kadar sürdüğünü söyler.
- **Bağlantısı verilebilen sıralama.** Sorgu, mod, birleştirme, denge ve kaynak sayfa adresinde durur; geri düğmesi adım adım öncekilere döner.
- **Okunmak için tasarlandı.** Koyu ve açık tema, telefon düzeni, klavye ve ekran okuyucu desteği; hareketi kapatanlar için animasyonsuz görünüm. Tarayıcı testleri iki temayı iki genişlikte axe ile denetler.
- **Demo derlemi.** Yeniden deneme, hız sınırlama ve devre kesici konularında on dört açık kaynak projeden seçilmiş dosyalar; 1.425 parça, ilk açılışta içe alınır ve ölçülür ([demo/corpus](demo/corpus/README.md)).
- **Gözlemlenebilirlik.** API'nin ve worker'ın metrikleri, trace'leri ve yapılandırılmış logları, hazır bir Grafana dashboard'uyla; hiçbir sorgunun metni bunlara girmez ([docs/OBSERVABILITY.md](docs/OBSERVABILITY.md)).

Hedef dışı olanlar: sonuçlardan yanıt metni üretmek ve hizmeti birden çok kullanıcıya sunmak. Rankwise parçaları bulur ve neden bulduğunu açıklar.

## Mimari

```mermaid
flowchart TB
  subgraph Clients
    UI["Web app<br/>React + TypeScript"]
    CLI["curl / scripts"]
  end
  subgraph Server["API (FastAPI)"]
    Q["Search<br/>keyword and vector at the same time"]
    EQ["Query embedding<br/>ONNX Runtime"]
    FU["Fusion and explanation<br/>RRF or weighted"]
    SRC["Sources and experiments<br/>accepts and limits"]
  end
  subgraph PG["PostgreSQL 16 + pgvector"]
    CH[("chunk<br/>text, tsvector (GIN), vector (HNSW)")]
    JOB[("source, experiment<br/>state and job queue")]
  end
  subgraph Work["Worker"]
    ED["Chunk embedding<br/>ONNX Runtime"]
    PAR["Parser process<br/>tree-sitter, Markdown, PDF"]
    GIT["Git fetch<br/>nothing checked out"]
    EXP["Experiment<br/>the same search, scored and timed"]
  end
  HOST["Public Git host"]
  OTEL["OpenTelemetry collector<br/>Prometheus, Tempo, Grafana"]

  UI & CLI --> Q
  UI & CLI --> SRC
  Q --> EQ
  Q --> FU
  Q -- "top 50 per side" --> CH
  SRC --> JOB
  JOB -- "claim (SKIP LOCKED), lease" --> GIT
  JOB --> EXP
  HOST -- https --> GIT
  GIT --> PAR --> ED
  ED -- "replace in one transaction" --> CH
  EXP --> CH
  Server & Work -. "metrics, traces" .-> OTEL
```

**Tek bir hibrit sorgu**

```mermaid
sequenceDiagram
  participant U as Web app
  participant A as API
  participant E as Embedding model
  participant P as PostgreSQL
  U->>A: GET /api/search?q=...&mode=hybrid
  par keyword side
    A->>P: parse the query, then ts_rank_cd over the GIN index, top 50
    P-->>A: keyword candidates
  and vector side
    A->>E: embed the query
    E-->>A: 384 numbers
    A->>P: nearest vectors by cosine distance, top 50
    P-->>A: vector candidates
  end
  A->>A: fuse: 1/(60 + keyword rank) + 1/(60 + vector rank)
  A->>P: load the top k with matched terms and their positions
  P-->>A: chunks
  A-->>U: results, contributions per side, time per stage
```

Anahtar kelime tarafı PostgreSQL'in `ts_rank_cd` işlevini kullanır; bu, eşleşmelerin birbirine yakınlığına bakan bir sıralamadır (cover density). BM25 değildir: bir kelimenin ne kadar seyrek olduğunu da, bir parçanın diğerlerine göre ne kadar uzun olduğunu da bilmez. Veri modeli, worker ve tehdit modeli [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) dosyasında, kararlar [docs/adr/](docs/adr/) klasöründe.

## Ekran görüntüleri

Demo derlemiyle çalışan yığından, headless bir tarayıcıyla alınmıştır.

### Oturum açma

İlk sayfa kurulumun erişim anahtarını ister ve onu yazdıran komutu gösterir. *Sign out* düğmesine basılmaz ve API yeniden başlamazsa tarayıcıdaki oturum on iki saat açık kalır.

![Koyu temada oturum açma sayfası: erişim anahtarını yazdıran komut, yanında Show düğmesiyle anahtar alanı, Sign in düğmesi ve oturumun 12 saat açık kalacağı notu; amber ve mor iki çizgi alanın önünde birleşiyor](docs/images/app/14-sign-in.png)

### Hibrit arama

Düz cümleyle sorulmuş bir soruya on sonuç. İlk sonuçta iki tarafın onu kaçıncı sıraya koyduğu, katkıların toplamı ve altında eşleşen kod satırları görülüyor.

![add random jitter to the delay için hibrit arama: ilk sonuç RetryPolicyBuilder.withJitter; anahtar kelimede 1., vektörde 2. sırada; iki parçalı puan çubuğu, hesabı, kodda işaretlenmiş kelimeler ve sağda sıra haritası](docs/images/app/01-search-hybrid.png)

### Açık tema

Aynı sayfanın açık teması. Siz seçene kadar sayfa sistem ayarını izler.

![Aynı hibrit arama açık temada; anahtar kelime için daha koyu amber, vektör için daha koyu mor](docs/images/app/02-search-light.png)

### Ağırlıklı birleştirme

Ağırlıklı birleştirme normalize edilmiş puanları toplar; her tarafın ne kadar sayılacağını denge belirler. Burada `Retry` fonksiyonu, anahtar kelimede en iyi eşleşme olduğu için ilk sıraya geçiyor.

![stop retrying after a maximum number of attempts için %50 anahtar kelime, %50 vektör ağırlıklı birleştirme: Retry, anahtar kelimeden 0,500 ve vektörden 0,163 ile ilk sırada; sıra haritası 10 sonuçtan 2'sini yalnızca bir tarafın bulduğunu söylüyor](docs/images/app/03-weighted-fusion.png)

### Yalnızca bir tarafın bulduğu sonuç

`WithMaxTries` vektör tarafında üçüncü, anahtar kelime tarafının 50 adayı arasında ise yok. Çubuk eksik tarafın yerini boş bırakır, sıra haritası da tek çizgisini gösterir.

![Vector only olarak işaretlenmiş 6. sonuç, WithMaxTries: çubuğun anahtar kelime parçası, no keyword rank yazılı, kesik çizgili boş bir kutu; sıra haritası 6. sıradan vektörde 3. sıraya giden tek çizgiyi öne çıkarıyor, altındaki süre paneli aşamaları listeliyor](docs/images/app/04-one-side-only.png)

### Anahtar kelime modu

Bir fonksiyonun tam adı. Tek taraf olunca toplanacak katkı da olmaz; çubuk ham puanı gösterir.

![resilience kaynağında AsRetryError için anahtar kelime araması: 4 sonuç; ilki 1,800 puanla Go fonksiyonu AsRetryError, adı hem yorumunda hem imzasında işaretli](docs/images/app/05-keyword-mode.png)

### Vektör modu

Aynı soru, yalnızca anlamına göre. Sıralamayı belirlemeseler de sorgudaki kelimeler burada da işaretlenir.

![stop retrying after a maximum number of attempts için vektör araması: go-retry README'sindeki MaxRetries bölümü 0,814 benzerlikle ilk sırada, ardından 0,798 ile stop_after_attempt.__call__ metodu geliyor](docs/images/app/06-vector-mode.png)

### Sıra haritası

Solda anahtar kelime sırası, ortada son sıra, sağda vektör sırası. 11 ile 50 arasındaki sıralar çizginin altındadır. Burada beşinci sonuç seçili: anahtar kelimede 2., vektörde 47. sırada.

<img src="docs/images/app/07-rank-map.png" alt="On sonucun sıra haritası: amber çizgiler anahtar kelime sıralarından birleşik sıralara, mor çizgiler oradan vektör sıralarına gidiyor; 5. sıra, anahtar kelimede 2. ve vektörde 47. sıraya giden çizgileriyle öne çıkarılmış, diğer çizgiler soluk" width="376">

### Kaynaklar

İndekslenmiş olanlar; parça sayısı, diller ve commit ile. Bir kaynak açılınca parçaları türlerine göre görünür.

![Kaynaklar sayfası: yüklenmiş ARCHITECTURE.md, sethvargo/go-retry deposu ve 1.425 parçalı demo derlemi resilience; açılmış halde 146 fonksiyon, 795 metot, 209 sınıf, 236 bölüm ve 39 paragraf görünüyor; sağda depo ya da belge ekleme formu](docs/images/app/08-sources.png)

### Süren içe alma

İndekslenmekte olan bir depo. Adımlar ve çubuk worker'ı izler.

![failsafe-lib/failsafe indekslenirken kaynaklar sayfası: fetch ve parse bitmiş, embed 1.654 parçanın 608'inde, store bekliyor; altında hazır olan üç kaynak listeleniyor](docs/images/app/09-ingestion.png)

### Deneyler

Her deney, varyantları ve en iyi puanıyla. İkincisi demonun varsayılan deneyi; ilk açılışta kendiliğinden çalışır.

![İki satırlı Experiments sayfası: Keyword, Vector ve Hybrid varyantlarıyla çalışmakta olan ve henüz sonucu bulunmayan Three modes ile bitmiş Keyword, vector and hybrid; altı varyantı var, en iyi nDCG@10 0,673 ile Hybrid weighted 0.7, sorgu kümesi resilience](docs/images/app/11-experiments.png)

### Karşılaştırma

Önce tek cümleyle sonuç, sonra her varyantın vektör aramasına göre farkı ve aralığı. Bir çizgi sıfırı kesiyorsa sorgular hangisinin daha iyi olduğunu göstermiyordur; sayfa da bunu söyler.

![Varsayılan deneyin 53 sorguluk karşılaştırma sayfası: Hybrid weighted 0.7, 0,673 ile en yüksek nDCG@10 değerine sahip ve +0,025 ile +0,116 arasındaki aralıkla +0,067 farkla Better olarak işaretli; Hybrid weighted 0.5, Hybrid RRF, Hybrid weighted 0.3 ve Keyword, sıfırı kesen aralıklarıyla No difference shown olarak işaretli](docs/images/app/12-comparison.png)

### Kazançlar ve kayıplar

Seçilen iki varyant için sorgu başına bir çubuk. Bir çubuğun üzerine gelince sorgu görünür; alttaki tablo her puanı kendi aramasına bağlar.

![Hybrid weighted 0.7 ile Vector karşılaştırması: 18 sorguda önde, 26 berabere, 9 sorguda geride; seçili ikinci çubuk withBackoff error delay must be < the maxDelay sorgusunu 0,43'e karşı 1,00 ile gösteriyor; alttaki sorgu tablosu Hybrid weighted 0.7'nin en çok kaybettiği sorgulardan başlıyor](docs/images/app/13-wins-and-losses.png)

### Dar ekranlar

390 piksel genişlikte ayarlar, sıra haritası ve süreler sonuçların üstünde birer satıra katlanır.

<img src="docs/images/app/10-narrow.png" alt="390 piksel genişliğinde ekranda hibrit arama: mod düğmeleri genişliği dolduruyor, Settings, Rank map ve Time kısa birer özetle tek satıra katlanmış, ardından puan çubuğu ve hesabıyla ilk sonuç geliyor" width="390">

## Teknoloji yığını

| Bileşen | Yol | Yığın |
|---|---|---|
| api | [`backend/src/rankwise/api`](backend/src/rankwise/api) | Python 3.12, FastAPI, Pydantic, psycopg 3 üzerinde SQLAlchemy 2 (async) |
| arama | [`backend/src/rankwise/search`](backend/src/rankwise/search) | PostgreSQL tam metin araması, pgvector, RRF ve ağırlıklı birleştirme |
| worker | [`backend/src/rankwise/ingest`](backend/src/rankwise/ingest) | Git, tree-sitter (Python, TypeScript, Go, Java), pypdf, yalıtılmış ayrıştırma süreci |
| değerlendirme | [`backend/src/rankwise/evaluation`](backend/src/rankwise/evaluation) | Recall, MRR ve nDCG, NumPy ile eşleştirilmiş bootstrap, YAML biçiminde sorgu kümeleri |
| embedding | [`backend/src/rankwise/embedding`](backend/src/rankwise/embedding) | CPU üzerinde ONNX Runtime, `BAAI/bge-small-en-v1.5` (384 boyut) |
| veritabanı | [`backend/migrations`](backend/migrations) | pgvector'lü PostgreSQL 16, uygulamanın bütün verisini tutar; Alembic migration'ları |
| web | [`web`](web) | React 19, TypeScript 6, Vite 8, wouter, valibot; nginx ile sunulur |
| gözlemlenebilirlik | [`deploy/observability`](deploy/observability) | OpenTelemetry SDK ve collector, Prometheus, Tempo, Grafana |
| testler | [`backend/tests`](backend/tests), [`web/e2e`](web/e2e) | pytest, Hypothesis, Vitest, Testing Library, axe ile Playwright |
| derleme ve CI | [`deploy`](deploy), [`.github/workflows`](.github/workflows) | Docker Compose, uv, npm, Ruff, mypy, ESLint, Prettier, GitHub Actions |

## Hızlı başlangıç

**Gereksinimler:** Docker ve Docker Compose. İlk derleme; temel imajlar, paketler ve embedding modeli için internet ister.

```sh
git clone https://github.com/ayberkaarda/rankwise.git
cd rankwise
docker compose -f deploy/docker-compose.yml up --build --detach --wait
bash scripts/smoke.sh
```

Compose; PostgreSQL'i, API'yi, bir worker'ı, web uygulamasını ve gözlemlenebilirlik servislerini başlatır, demo derlemini de deneyiyle birlikte kuyruğa ekler. `scripts/smoke.sh` çalışan yığını kontrol eder, derlem indekslenip ölçülene kadar bekler ve sonuç tablosunu yazar. Bu iş işlemcide yapılır: boştaki bir masaüstü makinede yaklaşık bir buçuk dakika, küçük ya da meşgul bir makinede birkaç dakika sürer.

Sayfa da API de bir erişim anahtarı ister. İlk başlatmada rastgele bir anahtar üretilir; şu komut onu yazar:

```sh
docker compose -f deploy/docker-compose.yml exec -T db access-token
```

<http://localhost:5480> adresini açıp bu anahtarla oturum açın. Oturum on iki saat açık kalır; siz kapatırsanız ya da API yeniden başlarsa daha erken biter.

| Servis | Adres | Erişim |
|---|---|---|
| Web uygulaması | <http://localhost:5480> | Erişim anahtarıyla açılan oturum |
| API | <http://localhost:8480/api> | Bearer token olarak erişim anahtarı. [`/api/health`](http://localhost:8480/api/health) herkese açık |
| API başvurusu | <http://localhost:8480/api/docs> | Açık. İstekleri denemek için *Authorize* düğmesine erişim anahtarı girilir |
| PostgreSQL | `127.0.0.1:55480` | İlk başlatmada üretilen parola |
| Grafana | <http://localhost:3480> | Giriş yok, salt okunur |
| Prometheus | <http://localhost:9480> | Giriş yok |
| Tempo | <http://localhost:3482/ready> (trace API'si, sayfası yok) | Giriş yok |
| OpenTelemetry collector | <http://localhost:4480> (HTTP üzerinden OTLP kabul eder) | Giriş yok |

Yığın çalışırken anahtarı değiştirmek için:

```sh
docker compose -f deploy/docker-compose.yml exec -T db access-token --new </dev/null   # another random one
docker compose -f deploy/docker-compose.yml restart api                                # uses it, and ends all sessions
```

Kendi anahtarınız için `--new` yerine `--set < token.txt` yazın; anahtar o dosyada durur. Anahtar `A-Z a-z 0-9 . _ ~ + / = -` karakterlerinden oluşur, 24 ile 1024 karakter arasındadır ve rastgele olmalıdır; örneğin bir parola yöneticisinden alın. Tahmin edilmesini engelleyen tek şey uzunluğudur. İki yol da anahtarı Compose yapılandırmasına, bir container'ın ortam değişkenlerine ya da bir loga yazmaz. `RANKWISE_ACCESS_TOKEN` yığını etkilemez; API'yi kaynaktan çalıştırırken kullanılır, `scripts/smoke.sh` ile tarayıcı testlerine de çalışan yığının anahtarını bildirir.

Komut satırından arayın. `api` fonksiyonu, erişim anahtarını ekleyen `curl` komutudur; bu ve sonraki bütün örneklerde kullanılır. Çalışan bir komutun argümanlarını bilgisayarın diğer kullanıcıları da görebildiği için anahtarı standart girdiden verir. Bash ya da Zsh gerekir:

```sh
TOKEN="$(docker compose -f deploy/docker-compose.yml exec -T db access-token </dev/null)"
api() { curl -s --config - "$@" <<<"oauth2-bearer = $TOKEN"; }

# Hybrid search with rank fusion, the default
api -G http://localhost:8480/api/search \
  --data-urlencode 'q=stop retrying after a maximum number of attempts' -d k=3

# Weighted fusion, 70 % vector
api -G http://localhost:8480/api/search \
  --data-urlencode 'q=stop retrying after a maximum number of attempts' \
  -d fusion=weighted -d alpha=0.7 -d k=3

# Keyword search only, with a required phrase and an excluded word
api -G http://localhost:8480/api/search \
  --data-urlencode 'q="exponential backoff" -jitter' -d mode=keyword -d k=3
```

Kendi kaynaklarınızı ekleyin; burada bir depo ve bir belge:

```sh
# Both answer 202 with the id of the source
api http://localhost:8480/api/sources -H 'Content-Type: application/json' \
  -d '{"kind": "repo", "uri": "https://github.com/sethvargo/go-retry"}'
api http://localhost:8480/api/sources -F file=@docs/ARCHITECTURE.md

# All sources, and the progress of one (use an id returned above)
api http://localhost:8480/api/sources
api http://localhost:8480/api/sources/<source-id>/status
```

Stratejileri demonun etiketli sorgularında karşılaştırın; aynı işi sayfadaki *New experiment* de yapar:

```sh
# The query sets, with their ids
api http://localhost:8480/api/eval-sets

# Start an experiment (answers 202 with its id)
api http://localhost:8480/api/experiments -H 'Content-Type: application/json' -d '{
  "name": "Three modes",
  "eval_set_id": "<eval-set-id>",
  "variants": [
    {"label": "Keyword", "mode": "keyword"},
    {"label": "Vector", "mode": "vector"},
    {"label": "Hybrid", "mode": "hybrid"}
  ]}'

# Its progress, and its results when it is done
api http://localhost:8480/api/experiments/<experiment-id>
```

Yığını durdurup verilerini silin:

```sh
docker compose -f deploy/docker-compose.yml down --volumes
```

**Eski bir sürümden mi geliyorsunuz?** Yığını yukarıdaki gibi başlatın. Veriler korunur: tablolar yeni sahibine geçer ve eski sabit parola `rankwise` geçersiz olur. Geri dönüş yoktur, çünkü eski sürümler o parolaya ihtiyaç duyar. API artık erişim anahtarı ister; kendi betikleriniz de onu göndermelidir. Docker bütün adres havuzlarının dolu olduğunu söylerse `docker network prune` kullanılmayan ağları siler.

### Kaynaktan çalıştırma

[uv](https://docs.astral.sh/uv/), Node.js 24, Git ve veritabanı için Docker gerekir. Her blok, deponun kökünden başlayarak kendi terminalinde çalışır.

```sh
# PostgreSQL on port 55480, and its roles
docker compose -f deploy/docker-compose.yml up --build --detach --wait db gateway-ops
docker compose -f deploy/docker-compose.yml run --rm roles
```

```sh
# API on port 8480
export RANKWISE_DATABASE_URL="$(docker compose -f deploy/docker-compose.yml exec -T db database-url </dev/null)"
export RANKWISE_ACCESS_TOKEN="$(docker compose -f deploy/docker-compose.yml exec -T db access-token </dev/null)"
cd backend
uv sync
uv run python -m rankwise.embedding.artifacts   # downloads the pinned model into .models/
uv run alembic upgrade head
uv run uvicorn --factory rankwise.api.app:create_app --port 8480 --loop asyncio:SelectorEventLoop
```

```sh
# Worker
export RANKWISE_DATABASE_URL="$(docker compose -f deploy/docker-compose.yml exec -T db database-url </dev/null)"
cd backend
uv run rankwise seed-demo   # queues the demo corpus and its experiment
uv run rankwise worker      # ingests and measures whatever is queued
```

```sh
# Web app on port 5480, passes /api on to port 8480
cd web
npm ci
npm run dev
```

Veritabanı parolası ve erişim anahtarı her kurulumda farklıdır. `database-url` adresi parolasıyla birlikte, `access-token` ise anahtarı yazar; sayfada da bu anahtarla oturum açılır. API anahtarsız başlamaz. Kaynaktan çalışırken iki süreç de tabloların sahibi olan rolle bağlanır ve Linux dışında ayrıştırma sürecinin sandbox'ı yoktur ([Güvenlik notları](#güvenlik-notları)). `--loop` seçeneği yalnızca Windows'ta gerekir; psycopg orada varsayılan olay döngüsünü kullanamaz. Ayarlar [docs/search.md](docs/search.md#settings) ve [docs/ingestion.md](docs/ingestion.md#limits-and-settings) dosyalarında listelenir.

## Gözlemlenebilirlik

Yığında bir OpenTelemetry collector, Prometheus, Tempo ve hazır bir dashboard'la gelen Grafana bulunur. Grafana bu dashboard'u giriş istemeden açar; ziyaretçiler bakabilir ama hiçbir şeyi değiştiremez.

- **Metrikler.** Moda göre (`rankwise_search_duration_seconds`) ve aşamaya göre (`rankwise_search_stage_duration_seconds`) arama gecikmesi, istekler ve hatalar, içe alma kuyruğu (`rankwise_ingest_queue_jobs`), sonuca göre içe almalar ve deneyler, worker'ını kaybeden işler (`rankwise_job_expired_leases_total`).
- **Trace'ler.** Her istek için bir trace ve aramanın her aşaması için bir span: `embed`, `keyword`, `vector`, `fuse` ve `explain`. İçe almaların ve deneylerin de trace'leri vardır. p95 panelindeki bir nokta ya da son aramalar tablosundaki bir süre, ait olduğu trace'i açar.
- **Loglar.** API ve worker her satıra `trace_id` içeren bir JSON nesnesi yazar.

Sorgular, belge metinleri, dosya adları ve URL'ler metriklere, trace'lere ya da loglara hiç girmez. Collector çalışmıyorsa geri kalan her şey eskisi gibi işler.

<img src="docs/images/app/grafana.png" alt="Yük altındaki Rankwise Grafana dashboard'u: en üstte anahtar kelime, vektör ve hibrit aramaların p50 ile p95 değerleri ve arama sayısı; zaman içinde moda göre p50 ve p95, izlenen aramalar için birer nokta; her mod için embed, keyword, vector, fuse ve explain aşamalarının ortalama süresi; son yavaş aramaların tablosu; saniyedeki istekler ve hatalar; içe alma kuyruğu, dakikada kaydedilen parçalar, sonuca göre içe almalar ve aşama başına ortalama süre; sonuca göre deneyler ve worker'ını kaybeden işler" width="900">

Bütün metrikler, trace yapısı, ayarlar ve ölçülen ek yük [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) dosyasında.

## Benchmark'lar

Etiketli 53 sorgu ve demo derleminin 1.425 parçası üzerinde altı varyant. Ölçümler 14 Aralık 2026'da, arka planda tarayıcı açıkken tek bir masaüstü makinede yapıldı (AMD Ryzen 5 7600, Windows üzerinde Docker Desktop, pgvector'lü PostgreSQL 16). Varyantlar ilk çalıştırmadan önce sabitlendi.

| Varyant | nDCG@10 | Recall@10 | MRR@10 | Vektöre göre fark, %95 aralığı | p50 / p95 (ms) |
|---|---:|---:|---:|---:|---:|
| Anahtar kelime | 0,493 | 0,533 | 0,552 | -0,112 (-0,226 ile +0,004) | 13,3 / 21,9 |
| Vektör | 0,606 | 0,701 | 0,659 | | 21,7 / 37,2 |
| Hibrit RRF (varsayılan) | 0,606 | 0,701 | 0,661 | +0,000 (-0,070 ile +0,072) | 28,1 / 46,0 |
| Hibrit ağırlıklı, %30 vektör | 0,584 | 0,648 | 0,639 | -0,022 (-0,114 ile +0,076) | 28,7 / 44,4 |
| Hibrit ağırlıklı, %50 vektör | 0,642 | 0,718 | 0,689 | +0,036 (-0,027 ile +0,104) | 28,3 / 43,5 |
| Hibrit ağırlıklı, %70 vektör | **0,673** | **0,737** | **0,730** | **+0,067 (+0,025 ile +0,116)** | 26,2 / 41,9 |

**Varsayılan kazanmıyor.** Sıra birleştirme, vektör aramasıyla berabere kalıyor. Daha iyi olduğu gösterilen tek varyant %70 vektörlü ağırlıklı birleştirme, çünkü yalnızca onun aralığı bütünüyle sıfırın üstünde.

**Neden?** Sıra birleştirme iki tarafa eşit söz hakkı verir. `respond with HTTP 429 and a Retry-After header in a Node server` sorgusunda bu işe yarıyor: yanıt anahtar kelimede 1., vektörde 6., birleşik listede 1. sırada. `ready-made logger that reports the error and how long until the next try` sorgusunda ise zarar veriyor: vektör araması bir yanıtı 2. sırada buluyor, anahtar kelime araması bulamıyor ve birleştirme onu 14. sıraya düşürüyor. Ağırlıklı birleştirme ilkinde 1., ikincisinde 2. sırayı koruyor.

**Başka sözcüklerle sorulan sorular her stratejide zayıf.** Koddaki kelimeleri kullanmayan 13 soruda hiçbir varyant 0,20 nDCG@10 değerine ulaşamıyor. En iyisi 0,199 ile vektör araması; anahtar kelime araması 0,043'te kalıyor.

Yine de varsayılan, sıra birleştirme olarak kalıyor: her derlem için ayarlanması gereken bir ağırlığı yok, %70 ise bu derlemde denenen üç ağırlığın en iyisiydi. Etiketli sorgularınız varsa kendi ölçümünüzü yapın. Bu, 53 sorguluk tek bir derlem; her aralık da tek bir karşılaştırma için geçerli, beş karşılaştırma yapıldığı için düzeltilmedi.

Kalite her çalıştırmada birebir aynı çıktı. Süreler üç çalıştırmanın sonuncusundan; medyanlar çalıştırmalar arasında varyant başına en fazla 3,5 ms oynuyor. `scripts/smoke.sh` bu tabloyu sizin makineniz için yazar, deneydeki *Run again* ölçümü yineler.

Sorgu türüne göre puanlar, her aşamanın süresi, indeks boyutları, yöntem ve bu rakamların sınırları [docs/benchmarks.md](docs/benchmarks.md) dosyasında.

## Testleri çalıştırma

```sh
docker run --detach --name rankwise-test-db --env POSTGRES_PASSWORD=postgres \
  --publish 127.0.0.1:55481:5432 pgvector/pgvector:pg16

cd backend
uv sync
uv run python -m rankwise.embedding.artifacts   # once
uv run ruff check && uv run ruff format --check && uv run mypy
export RANKWISE_TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:55481/postgres
uv run pytest                # all tests
uv run pytest tests/unit     # needs neither the database nor the model

cd ../web
npm ci
npm run lint && npm run format:check && npm run typecheck && npm test && npm run build
npx playwright install --only-shell chromium   # once
npm run e2e                                    # headless, against the build with a mocked API

# The same tests against a fresh running stack
export RANKWISE_ACCESS_TOKEN="$(docker compose -f ../deploy/docker-compose.yml exec -T db access-token </dev/null)"
RANKWISE_WEB_URL=http://127.0.0.1:5480 npm run e2e

docker rm --force --volumes rankwise-test-db
```

Entegrasyon testleri o sunucuda kendi veritabanlarını ve rollerini oluşturup siler. Bunun için superuser gerekir; bu yüzden yığının veritabanı kullanılmaz. Değişken tanımlı değilse testler başarısız olur. Sistem sınırlarını deneyen birkaç test yalnızca Linux'ta çalışır, diğer sistemlerde atlanır.

## CI

Tek bir workflow, `CI`, pull request'lerde ve `main` dalına yapılan push'larda salt okunur bir token ile çalışır:

- **backend:** Ruff, biçim denetimi, katı modda mypy; ardından pgvector'lü PostgreSQL ve gerçek embedding modeliyle bütün testler.
- **web:** Node.js 24 üzerinde ESLint, Prettier, tip denetimi, birim testleri, derleme ve headless tarayıcı testleri.
- **images and smoke test:** kabuk betiklerini ShellCheck ile, her imajın digest'iyle sabitlendiğini de bir betikle denetler, imajları derler, bütün Compose yığınını başlatır ve `scripts/smoke.sh` betiğini çalıştırır; betik oturum açıp kapatır, demo derlemi içe alınıp deneyi bitene kadar bekler, sonra bir aramayı Tempo ve Prometheus'ta izler. Ardından `scripts/check-isolation.sh`, container'ların yapamaması gerekenleri içeriden dener; `scripts/check-rotation.sh` ise erişim anahtarını değiştirip eskisinin işe yaramadığını doğrular.

## Güvenlik notları

Rankwise kendi makinenizde çalışmak için tasarlandı. **Tek bir erişim anahtarı vardır, kullanıcı hesabı yoktur:** anahtarı bilen herkes her şeyde arama yapabilir, kaynak ekleyebilir ve deney başlatabilir.

- **Oturum açma.** Sağlık kontrolü, oturum açmanın kendisi ve API başvurusu dışında API'nin her adresi anahtar ya da oturum ister. Anahtar rastgeledir; kendi seçtiğiniz anahtar da rastgele olmalıdır. Tarayıcı, hiçbir betiğin okuyamadığı ve anahtar hakkında bilgi vermeyen bir çerezde rastgele bir oturum kimliği alır. Bir dakika içinde on yanlış anahtardan sonra gelen yanlış anahtarlar 429 yanıtını alır. Bu bir uyarıdır, koruma değildir: kimse sizi dışarıda bırakamasın diye her anahtar yine karşılaştırılır; tahmin edilmesini engelleyen yalnızca anahtarın uzunluğudur. Anahtarlar ve oturumlar hiçbir loga, trace'e ya da metriğe girmez.
- **Çerezler port ayırmaz.** Tarayıcı, `localhost` çerezlerini `localhost` üzerindeki her porta gönderir. Orada çalışan başka bir programın `/api` altındaki bir adresini açarsanız oturumunuz o programa gider ve program tam erişim kazanır: siz oturumu kapatana ya da on iki saat dolana kadar her şeyi okuyabilir, kaynak ekleyebilir ve deney başlatabilir. Başka origin'lerden gelen istekleri denetlemek burada işe yaramaz, çünkü istekleri tarayıcınız değil programın kendisi gönderir. Rankwise için `http://127.0.0.1:5480` adresini kullanmak bunu ancak diğer programı `localhost` adıyla açar, `127.0.0.1` adıyla hiç açmazsanız önler; tarayıcı için bunlar iki ayrı host'tur. Başka bir porttaki sayfa yalnızca açık duruyorsa ve programı çerezi almıyorsa Rankwise'da hiçbir şeyi değiştiremez.
- **Yalnızca loopback.** Compose bütün portları `127.0.0.1` adresine bağlar; Grafana, Prometheus, Tempo ve collector da buna dahildir. Bu dördünde giriş yoktur; makinenizdeki her program ve her kullanıcı ölçümleri okuyabilir. Nginx yalnızca loopback adreslerini ve adlarını kabul eder, API ise `RANKWISE_ALLOWED_HOSTS` JSON listesindeki adlarla tam eşleşme arar. Sayfayı başkalarının erişimine açmadan önce önüne TLS kullanan bir reverse proxy koyun; yoksa anahtar ve oturum ağdan okunabilir biçimde geçer.
- **Veritabanı.** Migration'ların, API'nin ve worker'ın ayrı birer rolü vardır; her rol yalnızca ihtiyaç duyduğu haklara sahiptir ve hiçbiri superuser değildir. Parolalar ilk başlatmada üretilir ve her container yalnızca kendi parolasını okuyabilir. Superuser ağ üzerinden giriş yapamaz.
- **Ağlar.** Container'lar ayrı ağlardadır: worker Grafana'ya ve API'ye, web sunucusu ise API dışında hiçbir şeye ulaşamaz. İnternete yalnızca worker, Git için çıkabilir. Docker Desktop'ta bu çıkış, makinenizdeki portlara da ulaşır.
- **Container'lar.** Hiçbiri root olarak çalışmaz. API, worker, web sunucusu ve veritabanı capability'siz ve salt okunur dosya sistemiyle çalışır; süreç sayıları, ilk üçünde ayrıca bellek sınırlıdır.
- **Depo adresleri.** Yalnızca genel bir host adına `https` ile, kimlik bilgisi olmadan. Çözümlenen her adres genel olmalıdır ve Git denetlenen adreslere sabitlenir; böylece ikinci bir DNS yanıtı onu iç ağdaki bir servise yönlendiremez. Yönlendirmeler reddedilir.
- **Depo içeriği.** Commit, çalışma dizini olmayan (bare) bir depodan okunur. Hiçbir dosya diske açılmaz; bu yüzden hook'ların, filtrelerin, submodule'lerin ve sembolik bağların etkisi olmaz.
- **Dosyalar.** Her biri, kimlik bilgisi taşımayan bir alt süreçte, süre sınırıyla ayrıştırılır. Linux'ta, yani container'larda, bu sürecin 1 GiB bellek sınırı vardır ve bir seccomp filtresi ona hesaplama dışında bir şey bırakmaz: ağ, dosya ve başka süreçler kapalıdır. Windows ve macOS'ta kaynaktan çalıştırıldığında ne bu sınır ne de filtre vardır.
- **Sayfa.** Arama sonuçları herhangi bir depodan gelen metni gösterir; bu yüzden Content Security Policy sayfanın yalnızca kendi dosyalarını yükleyip çalıştırmasına izin verir. API, başka bir origin'den gelen güvenli olmayan tarayıcı isteklerini gövdeyi okumadan reddeder.
- **Telemetri.** Metriklere, trace'lere ve loglara sorgu, belge metni, dosya adı ya da URL girmez; hepsi yığının içinde kalır. Git hata verdiğinde loga yalnızca alt komut ve çıkış kodu yazılır. Collector, makinenizdeki her süreçten ölçüm kabul eder; yerel bir program yanlış ölçüm gönderebilir. Dashboard'u kanıt olarak kullanmayın.
- **Sınırlar.** Yüklemeler, indirmeler, dosyalar, metin, bekleyen işler, bütün indeksin boyutu ve bir isteğin veritabanında geçirdiği süre sınırlıdır ([Limits and settings](docs/ingestion.md#limits-and-settings)).

Ele alınan bütün tehditler ve alınan önlemler [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#untrusted-input) dosyasında listelenir.

## Proje durumu

| Faz | Kapsam | Durum |
|---|---|---|
| P0 | İskelet: API, veritabanı şeması, web sayfası, Compose yığını, CI | Tamamlandı |
| P1 | İçe alma: depolar ve belgeler, sözdizimine göre parçalar, yerel embedding, worker ve kuyruk | Tamamlandı |
| P2 | Arama: anahtar kelime, vektör ve hibrit, iki birleştirme yöntemi, açıklamalar, aşama başına süre | Tamamlandı |
| P3 | Web uygulaması: arama, açıklama, sıra haritası ve kaynaklar | Tamamlandı |
| P4 | Değerlendirme: etiketli sorgu kümesi, deneyler, aralıklar, karşılaştırma sayfası, benchmark'lar | Tamamlandı |
| P5 | Gözlemlenebilirlik: metrikler, trace'ler, yapılandırılmış loglar, Grafana dashboard'u | Tamamlandı |
| P5 sonrası | Oturum açma: tek bir erişim anahtarı, tarayıcıda oturumlar | Tamamlandı |

### Bilinen sınırlamalar

- **Tek bir derlemde ölçüldü.** Aynı konudaki on dört kütüphane üzerinde 53 sorgu. Sizin kodunuzda stratejilerin sırası farklı çıkabilir ([Limits of these numbers](docs/benchmarks.md#limits-of-these-numbers)).
- **Başka sözcüklerle sorulan sorular zayıf.** Kodla ya da yorumlarıyla ortak kelimesi olmayan bir soru, strateji ne olursa olsun çoğu zaman doğru parçayı kaçırır ([By kind of query](docs/benchmarks.md#by-kind-of-query)).
- **Sıra birleştirme uzlaşmayı öne alır.** Varsayılan ayarlarla, yalnızca bir tarafın bulduğu bir parça iki tarafın da bulduğu bir parçanın üstüne çıkamaz. Ağırlıklı birleştirmede böyle bir sınır yoktur ([Fusion](docs/search.md#fusion)).
- **BM25 değil.** Anahtar kelime tarafında seyrek kelimeler sık geçenlerden daha fazla sayılmaz, uzun parçalar için de uzunluk düzeltmesi yapılmaz.
- **İngilizce.** Metin araması yapılandırması da embedding modeli de İngilizcedir. Başka diller indekslenir ama kelime kökleri doğru bulunmaz.
- **Adlar tek kelimedir.** `withJitter` anahtar kelime tarafı için tek kelimedir, yani `jitter` onu orada bulmaz. Bir dosya yolu da tek kelimedir; bu yüzden bir klasör adı içindeki dosyaları seçmez ([Query syntax](docs/search.md#query-syntax)).
- **Uzun parçaların vektörü eksiktir.** Model 512 token okur. Demo derlemindeki 1.425 parçanın 39'u daha uzundur ve vektörleri yalnızca baş kısımlarını kapsar.
- **Dört programlama dili.** Diğer dillerdeki kod ve sözdizimi hatası olan dosyalar atlanır. Sabitlerin, değişkenlerin ve tip takma adlarının (type alias) kendi parçaları yoktur.
- **Kaynak güncellenirken sonuçlar eski kalabilir.** Güncelleme başarıyla bitene kadar aramalar önceden indekslenmiş sürümü kullanır. Güncelleme başarısız olursa bu durum bir sonraki başarılı güncellemeye kadar sürer.
- **Yalnızca herkese açık depolar.** Varsayılan dal okunur; dal seçimi ve bir Git sunucusunda oturum açma yoktur.
- **Kaynaklar ve deneyler silinemez.** Bunları kaldırmak henüz ne sayfadan ne de API'den mümkün.
- **Herkes için tek anahtar.** Hesap, rol ve yetki ayrımı yoktur; kimin ne yaptığı da kaydedilmez. Oturumlar API'nin belleğinde durur, yeniden başlatınca kapanır.
- **Aynı anda tek iş.** Worker ya bir içe almayı ya da bir deneyi yürütür, ikisini birden yürütmez; böylece ölçülen süreler bozulmaz. İçe almalar normalde önceliklidir, başlamaya hazır bir deneye en geç üç içe almadan sonra sıra gelir. Sürmekte olan bir deney, bekleyen içe almalara en fazla iki kez yol verir.

## Proje yapısı

```text
rankwise/
├── backend/
│   ├── src/rankwise/
│   │   ├── api/           FastAPI uygulaması: oturum açma, sağlık kontrolü, kaynaklar, arama ve deneyler
│   │   ├── search/        Sorgu sözdizimi, adaylar, birleştirme, eşleşen kelimeler
│   │   ├── ingest/        Kuyruk, worker, Git erişimi, parçalayıcılar, ayrıştırma süreci
│   │   ├── embedding/     Sabitlenmiş model dosyaları ve ONNX ile embedding
│   │   ├── evaluation/    Etiketli sorgu kümeleri, deneyler, metrikler ve aralıklar
│   │   └── db/            Tablolar ve oturumlar
│   ├── migrations/        Alembic migration'ları
│   └── tests/             Birim ve entegrasyon testleri
├── web/                   Birim testleriyle React uygulaması, e2e/ içinde Playwright testleri
├── demo/
│   ├── corpus/            On dört açık kaynak projeden sabitlenmiş dosyalar, her biri kendi lisansıyla
│   └── golden/            Bu derlem için yanıtları elle etiketlenmiş 53 sorgu
├── deploy/                Compose dosyası, Dockerfile'lar ve nginx yapılandırması
│   ├── database/          Rolleri ve erişim anahtarını oluşturan betiklerle PostgreSQL imajı
│   ├── gateway/           Makinedeki portların arkasındaki aktarıcı
│   └── observability/     Collector, Prometheus, Tempo ve dashboard'larıyla Grafana
├── scripts/               Çalışan bir yığın için smoke.sh, check-isolation.sh ve check-rotation.sh, imajların sabitlendiğini denetleyen bir betik
├── docs/                  Mimari, arama, içe alma, benchmark'lar, gözlemlenebilirlik, karar kayıtları, ekran görüntüleri
└── .github/workflows/     CI: backend, web, imajlar ve smoke testi
```

## Dokümantasyon

Belgeler İngilizcedir.

| Belge | İçerik |
|---|---|
| [docs/search.md](docs/search.md) | Arama API'si: sorgu sözdizimi, iki taraf, birleştirme hesabı, filtreler, yanıt, süreler, hatalar, ayarlar |
| [docs/ingestion.md](docs/ingestion.md) | Kaynaklar: neyin kabul edildiği, aşamalar, kod ve metin parçaları, parça anahtarları, embedding, sınırlar ve ayarlar |
| [docs/benchmarks.md](docs/benchmarks.md) | Varyant başına kalite ve gecikme, aralıklar, sorgu türleri, aşamalar, indeks boyutları, yöntem, yeniden üretme, kendi deneyleriniz ve sorgu kümeleriniz |
| [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) | Dashboard, trace'ler, bütün metrikler, loglar, hiçbir zaman kaydedilmeyenler, ayarlar, ölçülen ek yük |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Tasarım, dağıtım, oturum açma, worker ve kuyruğu, güvenilmeyen girdi, değerlendirme, veri modeli |
| [docs/STATUS.md](docs/STATUS.md) | Fazlar ve açık sorular |
| [docs/adr/](docs/adr/) | Karar kayıtları: [0001](docs/adr/0001-rank-based-fusion.md) sıraya dayalı birleştirme, [0002](docs/adr/0002-syntax-aware-code-chunks.md) sözdizimine göre kod parçaları, [0003](docs/adr/0003-local-embeddings.md) yerel embedding |
| [demo/corpus](demo/corpus/README.md) | Demo derlemindeki her dosyanın kaynağı, commit'i ve lisansı |
| [demo/golden](demo/golden/README.md) | Etiketli sorgu kümesi: format, parça anahtarları ve etiketleme kuralları |

## Katkı

Bu kişisel bir portfolyo projesidir ve şu an dışarıdan katkıya açık değildir; issue'lar ve öneriler memnuniyetle karşılanır. Çalışma düzeni: her değişiklik için bir dal, küçük ve odaklı commit'ler, birleştirmeden önce yeşil CI.

## Lisans

[MIT Lisansı](LICENSE) ile yayımlanmıştır. [`demo/corpus`](demo/corpus/README.md) içindeki dosyalar kendi projelerinin lisanslarını korur; web uygulamasının yazı tipleri [SIL Open Font License](web/public/fonts/OFL.txt) altındadır.
