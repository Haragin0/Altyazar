# Altyazar

Herhangi bir videonun (yerel dosya ya da link) konuşmasını otomatik olarak yazıya döker, seçtiğiniz dil(ler)e çevirir ve altyazı olarak ekler.

- **Konuşma tanıma:** faster-whisper `large-v3`, toplu çözümlemeyle (RTX 3060'ta gerçek zamanın ~40 katı hızında; GPU yoksa işlemciyle çalışır). Kelime zamanları konuşmanın başlayıp bittiği anlara hizalanır.
- **Çeviri:** arayüzden seçilir:
  - çevrimdışı ve ücretsiz **NLLB-200**
  - çevrimdışı **yerel dil modeli** (Hy-MT3-7B, llama.cpp ile; ekran kartı gerekir). Sözlüğü uygular, bağlamı kullanır. Hazırlandıysa varsayılan motordur.
  - **DeepL API**
- **Kaynak:** video/ses dosyaları ve linkler (YouTube vb., yt-dlp ile)
- **Çıktılar:**
  - `.srt` / `.vtt` altyazı dosyası
  - videoya **gömülü** altyazı (oynatıcıda açılıp kapatılabilir)
  - videoya **yakılmış** altyazı (görüntüye kalıcı olarak işlenir)

![Düzenleyici: altyazı listesi, video ve zaman çizelgesi](docs/duzenleyici.png)

| Ana ekran | Yeni altyazı |
|---|---|
| ![Ana ekran](docs/ana-ekran.png) | ![Yeni altyazı penceresi](docs/yeni-altyazi.png) |

**İçindekiler:** [Kurulum dosyası](#kurulum-dosyası-python-gerekmez) · [Kaynak koddan kurulum](#kurulum-windows-kaynak-koddan) · [Kullanım](#kullanım) · [Komut satırı](#komut-satırı) · [DeepL](#deepl) · [Yerel dil modeli](#yerel-dil-modeli) · [Kalite ölçümü](#kalite-ölçümü) · [Notlar](#notlar) · [Geliştirme](#geliştirme) · [Lisans](#lisans)

## Kurulum dosyası (Python gerekmez)

Windows 10 ya da 11 (64 bit) gerekir. [Releases](https://github.com/quantumpunch/Altyazar/releases/latest) sayfasından `Altyazar-Kurulum-<sürüm>.exe` dosyasını indirip çalıştırın. Dosya dijital imzalı olmadığı için Windows "bilinmeyen yayımcı" uyarısı gösterebilir: **Ek bilgi → Yine de çalıştır**. Kurulum:
- Python, uygulama ve ffmpeg'i içerir; bilgisayara ayrıca bir şey kurmanız gerekmez.
- Kullanıcı klasörüne kurulur (`%LOCALAPPDATA%\Programs\Altyazar`), yönetici izni istemez. Başlat menüsüne (isteğe bağlı olarak masaüstüne) kısayol ekler.
- İlk açılışta kurulum sihirbazı gelir. Sihirbaz ve **Araçlar** menüsü gerekenleri bir kez indirir:
  - **GPU desteğini kur** (~600 MB): NVIDIA ekran kartı için CUDA kütüphaneleri. Sistem kontrolü ekran kartını bulup kütüphaneleri bulamazsa bu düğmeyi gösterir. Kurulmazsa uygulama işlemciyle (daha yavaş) çalışır.
  - **Yerel dil modelini hazırla** (~5,5 GB) ve **NLLB çeviri modelini hazırla** (~5,5 GB indirme): çevrimdışı çeviri motorları.
  - Whisper modeli ilk transkriptte kendiliğinden iner (large-v3 ~3 GB).
- Kaldırırken ayarlar ve indirilen modeller silinmez. Yer açmak için `%LOCALAPPDATA%\OtoVideoAltyazi` (modeller, önbellek) ve `%APPDATA%\OtoVideoAltyazi` (ayarlar) klasörlerini elle silebilirsiniz.

**Paketi oluşturmak** (proje klasöründe, geliştirme ortamı kuruluyken):

```powershell
.\.venv\Scripts\python scripts\paket_olustur.py             # dist\Altyazar\ (taşınabilir klasör)
.\.venv\Scripts\python scripts\paket_olustur.py --kurulum   # + dist\Altyazar-Kurulum-<sürüm>.exe
```

- **Nasıl çalışır:**
  - Bu bilgisayardaki Python 3.12'yi testler, tkinter ve belgeler olmadan kopyalar.
  - Uygulamayı ve bağımlılıklarını bu kopyaya kurar.
  - ffmpeg'i, simgeyi ve hazırlık betiklerini ekler.
- **Boyut:** paket klasörü ~0,9 GB tutar; bunun ~230 MB'ı ffmpeg'dir. Kullanılmayan PySide6 WebEngine bileşeni (~340 MB) pakete girmez. Kurulum dosyası sıkıştırılmış hâliyle ~225 MB'tır, derleme ~5 dk, kurulum ~40 sn sürer.
- **ffprobe gerekmez:** video bilgisi (süre, boyut, kodekler, kare hızı) uygulamanın kendi PyAV kütüphanesiyle okunur; pakete yalnızca ffmpeg.exe girer. Eski bir kurulumun üzerine kurulurken kalan ffprobe.exe silinir. ffmpeg'i kendiniz kurduysanız ffprobe'un yanında olması da gerekmez.
- **Kurulum dosyası** için [Inno Setup 6](https://jrsoftware.org/isinfo.php) gerekir: `winget install JRSoftware.InnoSetup`. Kurulum betiği `paket\kurulum.iss` dosyasıdır.
- **ffmpeg lisansı:** paketteki ffmpeg, Gyan Doshi'nin GPL-3.0 lisanslı derlemesidir. Lisans metni ve kaynak kod bağlantıları paketteki `ffmpeg\` klasöründedir.
- **Taşınabilir kullanım:** `dist\Altyazar\` klasörü kurulum yapmadan başka bir yere kopyalanıp `Altyazar.bat` ile de açılabilir.

## Kurulum (Windows, kaynak koddan)

**Gerekenler:**
- Python **3.12**. 3.13 ve 3.14 henüz desteklenmiyor; ML paketlerinin hazır sürümleri 3.12 için var.
- Hızlı çalışma için NVIDIA ekran kartı. Zorunlu değildir.

Proje klasöründe PowerShell'de sırasıyla şunları çalıştırın:

1. Sanal ortamı oluşturun ve paketleri kurun:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python -m pip install -e ".[gpu,dev]"
   ```

   - `gpu` ek grubu, NVIDIA GPU için CUDA kütüphanelerini (cuBLAS ve cudart, ~600 MB) kurar. GPU yoksa yalnızca `pip install -e .` yeterlidir. cuDNN gerekmez: ctranslate2 4.9, Whisper'ı yalnızca cuBLAS ile GPU'da çalıştırır.
   - `dev` ek grubu testler içindir.

2. ffmpeg'i kurun (gömme ve yakma için gerekli):

   ```powershell
   winget install Gyan.FFmpeg
   ```

3. Çevrimdışı çeviri modelini bir kez hazırlayın:

   ```powershell
   .\.venv\Scripts\python scripts\nllb_donustur.py
   ```

   - ~5,5 GB indirir, sonuç ~1,4 GB tutar.
   - Daha hafif seçenek: `--model 600M`.
   - En büyük seçenek: `--model 3.3B`. ~17,5 GB indirir, sonuç ~3,4 GB tutar, dönüştürürken ~20 GB bellek ister. Ölçüm setinde 1.3B'den belirgin şekilde iyi çıkmadı (bkz. [ölçümler](docs/olcumler.md)).
   - Bu adım uygulamadaki **Araçlar → NLLB çeviri modelini hazırla** menüsünden de yapılabilir.
   - İsteğe bağlı olarak [yerel dil modelini](#yerel-dil-modeli) de hazırlayabilirsiniz.

4. Sistemi kontrol edin:

   ```powershell
   .\.venv\Scripts\python -m otoaltyazi.cli doctor
   ```

Whisper modeli (`large-v3` ~3 GB) ilk transkriptte otomatik olarak `models\whisper` klasörüne indirilir. Ekran kartı belleği azsa (yaklaşık 6 GB ve altı) **İş ayarları → Tanıma**'dan `large-v3-turbo` seçin. Daha hafiftir, ama Türkçede biraz daha fazla hata yapar. **Türkçe videolar** için aynı yerdeki **Dile özel modeller** grubunda **Türkçe videolarda Bitig** anahtarını açın (~3,1 GB, ilk Türkçe videoda indirilir). Ana model değişmez: video Türkçeyse Bitig, başka bir dildeyse ana model çalışır; dil "Otomatik algıla" ise önce dil bulunur (birkaç saniye). Eski sürümlerde ana model olarak seçilen Bitig bu anahtara kendiliğinden taşınır. Türkçeye özel ince ayarlı bir large-v3 olan bu model, ölçümde Türkçe kelime hatasını %5,3'ten %4,1'e indirdi (bkz. [ölçümler](docs/olcumler.md)). Bitig, Common Voice verisiyle eğitildi; bu verinin koşulları, model çıktısının makine üretimi olduğunun belirtilmesini istiyor.

## Kullanım

### Masaüstü uygulaması

`Altyazar.bat` dosyasına çift tıklayın. Konsoldan başlatmak için:

```powershell
.\.venv\Scripts\python -m otoaltyazi
```

İlk açılışta (henüz ayar dosyası yokken) pencerenin içinde **karşılama ekranı** (kurulum sihirbazı) açılır. Soldaki listede altı adım vardır; görülen adımlara tıklayarak dönülebilir:
1. **Hoş geldiniz:** uygulamanın ne yaptığını ve verilerin nerede kaldığını anlatır. Sistem kontrolü bu sırada arka planda başlar.
2. **Bilgisayarınız:** ekran kartının kullanılıp kullanılamayacağını söyler; GPU, ffmpeg, modeller, DeepL ve yt-dlp sonuçlarını listeler. Kontrol ~30 sn sürebilir, beklemeden devam edilebilir.
3. **Konuşma tanıma:** model kartları ve videoların dili. Ekran kartı varsa `large-v3`, yoksa `large-v3-turbo` önerilir; en hızlısı `small` da seçilebilir (bkz. [ölçümler](docs/olcumler.md), "Ekran kartı olmadan"). Kartlarda indirme boyutu, ekran kartı yoksa 1 saatlik videonun yaklaşık süresi de yazar. Siz bir kart seçtiyseniz geç gelen kontrol sonucu seçiminizi değiştirmez.
4. **Çeviri:** hedef dil ve motor. Hazır olmayan motorlar için ne gerektiği yazar, **Şimdi hazırla…** ile buradan hazırlanabilir. DeepL anahtarı Windows Kimlik Bilgisi Yöneticisi'nde saklanır.
5. **Altyazı görünümü:** video türüne göre hazır şablon ve çıktı klasörü.
6. **Hazır:** seçimlerin özeti.

Ayarlar ancak **Kaydet ve başla**'ya basınca kaydedilir; **Şimdilik geç** hiçbir ayarı değiştirmez. Ekran **Yardım → Kurulum sihirbazı** ile yeniden açılabilir.

Arayüz **Stüdyo** görünümündedir:
- **Sol şerit:** ana ekran, düzenleyici ve iş kuyruğu arasında geçiş. Düzenleyicideyken proje sözlüğü düğmesi de görünür. En altta **Ayarlar** vardır.
- **Menüler:** menü çubuğu yoktur; Dosya, Düzen, Araçlar, Görünüm ve Yardım menüleri düzenleyicinin başlığındaki **⋯** düğmesindedir. Kısayollar (Ctrl+S, Ctrl+F, F8 …) her yerde çalışır.
- **Tema:** **Görünüm → Tema** menüsünden **Stüdyo (koyu)** (yeni kurulumlarda varsayılan), **Stüdyo (açık)** ya da **Sistemle aynı** (Windows'un açık/koyu ayarını izler) seçilir. Seçim hatırlanır ve hemen uygulanır.

Uygulama **ana ekranla** açılır. Ekran yukarıdan aşağıya üç bölümdür:
- **Yeni altyazı:** büyük **Yeni altyazı oluştur** kutucuğu, **Linkten başla** ve **Toplu iş** (iş kuyruğu).
- **Hazır şablonlar:** Dikey video, YouTube / yatay video ve Yayın kalitesi. Her kartta videonun biçimini ve altyazının yerini gösteren küçük bir önizleme vardır; seçili şablonda "Seçili" yazar. Bir şablona tıklamak onu uygular ve yeni altyazı penceresini açar.
- **Yeni şablon oluştur:** hazır şablonların yanındaki kesik çizgili kart (aynısı **Yeni altyazı** penceresinin Şablon adımında da vardır). Açılan pencere şu anki ayarlarınızla dolu gelir:
  - **Nereden başlayalım?** Yatay, Dikey ya da Sinema seçilirse o biçimin önerilen kuralları gelir.
  - Satır uzunluğu ve sayısı, okuma hızı, görünme süreleri, altyazının videoya nasıl ekleneceği, yazının konumu, rengi, boyutu, koyu kutu ve kelime vurgusu ayarlanır. Sağdaki önizleme seçimlerle birlikte değişir. Görünüş ayarları yalnızca yakılmış videoda ve .ass dosyasında geçerlidir.
  - Kaydedilen şablon seçili gelir. Kartındaki **⋯** ile düzenlenir, kopyalanır ya da silinir. Hazır şablonlar değiştirilemez ama sağ tıklayıp **Kopyasından yeni şablon…** denebilir.
  - Şablonlar `%APPDATA%\OtoVideoAltyazi\sablonlar.json` dosyasında durur; komut satırında adıyla kullanılır: `--profile "Podcast kliplerim"`.
- **Son projeler:** videodan alınmış küçük resim, süre ve ne zaman açıldığıyla kart ızgarası; tıklayınca proje kaldığınız yerden açılır. Sağ üstte **Proje aç…** vardır.

**Yeni altyazı** penceresi ortada açılır (Esc ya da dışına tıklamak kapatır). Ana ekrana bir video sürükleyip bırakmak da bu pencereyi açar. Kartlardaki seçimler hemen kaydedilir:
1. **Video:** bırakma alanına sürükleyin ya da tıklayıp seçin; altındaki kutuya link yapıştırıp **Ekle** de diyebilirsiniz. Video hemen işlenmez: alanda adıyla bekler (köşedeki × ile kaldırılır). **Başlat** transkript, çeviri ve dışa aktarmayı sırayla çalıştırır; **Yalnızca aç** videoyu düzenleyicide açar (link ise indirir), adımları siz başlatırsınız. Bırakılan proje dosyası beklemeden açılır.
2. **Altyazı hangi dilde olsun?** **Videonun dilinde** çeviri yapmaz. Dil kartları (Türkçe, İngilizce ve seçtiğiniz diğer diller) tıklandıkça seçilir ya da bırakılır; birden çok dil seçilebilir ve ilk seçilen dil yakılan / varsayılan altyazı olur. **Başka dil**, çeviri motorunun desteklediği bütün dilleri aranabilir bir listede açar. Dil kartlarının altındaki **Çift dilli altyazı** anahtarı açıkken çevirinin üstünde orijinal metin de yazılır (bir çeviri dili seçiliyken kullanılabilir).
3. **Şablon:** ana ekrandaki hazır şablonlar (aşağıdaki tablo) ve kendi şablonlarınız.
4. **Altyazı videoya nasıl eklensin?** **Ayrı dosya** (.srt), **Videoya göm** (yeniden kodlamadan altyazı izi) ya da **Videoya yak** (görüntüye işlenir). Bu seçim şablonu bozmaz; .vtt ve .ass gibi ek dosya seçimleri korunur.

Model, çeviri motoru, tanıma ve çıktı ayarları gibi diğer her şey pencerenin altındaki **Gelişmiş ayarlar** bölümündedir: tıklayınca Tanıma, Çeviri ve Çıktılar sekmeleri açılır, oradaki değişiklikler kartlara hemen yansır. Düzenleyicideki **İş ayarları** düğmesi aynı ayarları sağdan açılan sayfada gösterir.

Profil yalnızca altyazı kurallarını, çıktıları ve yakma stilini ayarlar; dil ve motor seçimine dokunmaz:

| Profil | Kurallar | Çıktı |
|---|---|---|
| YouTube / yatay video | 42 karakter, 2 satır, 20 krk/sn, en çok 6 sn | .srt |
| Yayın kalitesi (Netflix tarzı) | 42 karakter, 2 satır, 17 krk/sn, 5/6–7 sn | .srt |
| Dikey video (Shorts, Reels, TikTok) | 24 karakter, 2 satır, en çok 3,5 sn | .srt ve yakılmış video; altyazı alttaki düğmelerin üstünde, konuşulan kelime vurgulu |

Ayarlar hiçbir profile uymuyorsa ana ekran "özel kurallar kullanılıyor" yazar.

**İş kuyruğu** (ana ekrandaki **Toplu iş** kutucuğu ya da **Dosya → İş kuyruğu**, Ctrl+Shift+K) birden çok videoyu sırayla işler:
- Ana ekrana birden çok dosya ya da bir klasör bırakınca hepsi kuyruğa eklenir. Kuyruk sayfasında da dosya, klasör ya da link eklenebilir; her satıra bir link yapıştırılabilir.
- Her iş, **eklendiği andaki** ayarlarla (profil, hedef diller, motor, çıktılar) baştan sona çalışır: transkript, çeviri, dışa aktarma. Örneğin bir videoyu dikey profille, sonrakini YouTube profiliyle ekleyebilirsiniz.
- Hatalı iş kuyruğu durdurmaz; hata satırda görünür ve **Yeniden dene** ile tekrar sıraya girer.
- Aynı klasöre aynı adla çıktı yazacak videolar (ör. `a.mp4` ve `a.mkv`) eklenirse uygulama uyarır.
- **Duraklat** çalışan işi bitirir, yenisini başlatmaz. Çalışan işi iptal etmek kuyruğu da duraklatır.
- Kuyruk ayar klasöründe saklanır; uygulama kapanıp açılınca kaldığı yerden sürer.
- Biten işe çift tıklayınca projesi düzenleyicide açılır.
- Kuyruk çalışırken düzenleyicideki iş düğmeleri sıradaki işi bekler (aynı anda iki iş GPU belleğini aşabilir). Listede düzenleme yapmaya devam edebilirsiniz.
- Sıradaki iş düzenleyicide açık olan videoyu işleyecekse proje önce kaydedilir ve iş bitene kadar düzenlemeye kapanır; iş bitince yeni hâliyle yeniden açılır.

Komut satırında her komut `--settings ayar.json` ile ayrı bir ayar dosyası kullanabilir; kuyruk bunu kullanır.

Ana ekrana sol şeritten ya da **Dosya → Ana ekran** (Ctrl+Shift+H) ile dönebilirsiniz. Düzenleyici Clipchamp'e benzer: üstte proje adı ve düğmeler, solda altyazı listesi, ortada video önizlemesi, sağda araç şeridi, en altta zaman çizelgesi. Videonun altında ince ilerleme çubuğu, süre, ortada 5 sn geri / oynat / 5 sn ileri ve önizlemede gösterilecek altyazı seçimi vardır. İlerleme çubuğunda tıklanan yere gidilir; video açılınca ilk karesi görünür. Çubuğun sağında **seçili satırı tekrar tekrar çalma** (Ctrl+R), **hız** (0,5×–2×) ve **ses düzeyi** vardır; ses düzeyi sonraki açılışta hatırlanır. Zaman çizelgesinin üstündeki araç çubuğunda geri al, yinele, böl, birleştir, sil ile yakınlaştırma düğmeleri bulunur. Başlıkta şunlar vardır:
- **Ana düğme** projenin durumuna göre sıradaki işi gösterir: video yokken **Video aç…**, video varken **Transkript çıkar**, çevrilecek satır varken **Çevir**, gerisinde **Dışa aktar**. Yanındaki ok öbür adımları ve **Hepsini otomatik yap**'ı açar.
- **Durum etiketi** kontrol bekleyen satır ve olası atlanmış konuşma sayısını gösterir; tıklayınca sıradakine gider. İş sürerken yerinde aşama, ilerleme ve **İptal** görünür.
- **⋯** bütün menüler.

Sağdaki araç şeridinde:
- **Ayarlar** (İş ayarları) tanıma, çeviri ve çıktı seçimlerini sağdan açılan bir sayfada üç sekmede, başlıklı ayar gruplarında toplar; aç/kapa seçenekler anahtardır. Esc, **Bitti** ya da sayfanın dışına tıklamak kapatır.
- **Stil** yakılmış altyazının önizlemesini açar (Ctrl+P), **Bul** bul ve değiştiri açar (Ctrl+F).
- **Günlük** (Ctrl+L): çalışan işlerin ayrıntılı çıktısı.

Düzenleyicide:

1. Bir video sürükleyip bırakın ya da **Video aç…** ile seçin. Link bırakırsanız ana düğme **İndir ve transkript çıkar** olur.
2. **İş ayarları**'ndan şunları seçin:
   - videonun dili (otomatik algılanabilir)
   - hedef dil(ler)
   - çeviri motoru
   - çıktı türleri
3. Ana düğmeyle adım adım ilerleyin ya da ok menüsünden **Hepsini otomatik yap**'ı seçin:
   - **Transkript çıkar:** konuşma yazıya dökülür ve altyazı satırları listede görünür.
   - **Çevir:** satırlar seçilen dillere çevrilir.
   - **Dışa aktar:** dosyalar ve videolar oluşturulur.
4. Videonun altındaki **zaman çizelgesi** üstte sesin dalga formunu, altında ayrı izlerde altyazı satırlarını bloklar halinde gösterir:
   - İzler: **Orijinal** ve her çeviri dili (en çok üç; listede görünen dil orijinalin hemen altında). Seçili satır listedeki dilin izinde dolu renkle görünür; çevirisi olmayan satır kesikli çerçevelidir. Bloklar her izde aynı zamandadır: hangi izde sürüklerseniz sürükleyin satırın zamanı değişir.
   - Bloğun kenarını sürükleyerek başlangıcı ya da bitişi, gövdesini sürükleyerek satırın tamamını kaydırabilirsiniz. Satırlar birbirinin üstüne binmez.
   - Boş yere tıklayınca video o ana gider. Tekerlek kaydırır, Ctrl+tekerlek yakınlaştırır.
   - Kontrol bekleyen satırların kenarları turuncudur. Oynatırken çizelge oynatma çizgisini izler.
   - **Olası atlanmış konuşma** turuncu, kesikli ve taralı bölgelerle gösterilir. Bunlar konuşma ya da konuşma kadar yüksek ses olup hiç kelime çıkmamış yerlerdir. Sayıları başlıktaki durum etiketinde görünür; **Ctrl+F8 / Ctrl+Shift+F8** ile aralarında gezilir. Müzik, gülme ya da efekt de olabilirler. Dinleyin, konuşma varsa çözdürün:
     - **Ses sınıflandırıcıyla ayıklama:** transkriptten sonra her bölge bir ses sınıflandırıcıyla (CED-mini, AudioSet'in 527 sınıfı) puanlanır. Konuşma sayılmayanlar, yani müzik, efekt ve kahkaha, silinmez: noktalı ve soluk çizilir, sayıya katılmaz, Ctrl+F8 onları atlar. Üzerine gelince nedeni yazar; dinleyip yine çözdürebilirsiniz.
     - Model ilk kullanımda GitHub'daki sherpa-onnx sürümlerinden indirilir (~46 MB arşiv, Apache-2.0) ve SHA-256 ile doğrulanır. İşlemcide çalışır; 2,5 dakikalık bölümde 1 saniyeden kısa sürer. İndirilemezse bölgelerin hepsi eskisi gibi gösterilir.
     - Eski projeler için **Düzen → Olası atlanmış konuşmaları sınıflandır**. Kapatmak için **Ayarlar → Transkript → Olası atlanmış konuşmaları ses sınıflandırıcıyla ayıkla**.
   - **Bu aralığı yeniden çöz:** işaretli bölgeye, bir satıra ya da **Shift ile sürükleyerek seçtiğiniz** aralığa sağ tıklayın. Aralık, konuşma bölgesi tespiti (VAD) olmadan yeniden çözülür ve oradaki satırların yerine geçer. Videonun dili için açılmış dile özel model (ör. Türkçede Bitig) varsa o kullanılır. Yeni satırların çevirisi güncel değil sayılır (Çevir yalnızca onları çevirir). **Ctrl+Z** ile geri alınır; proje kaydedilene kadar dosya değişmez.
   - **Sahne geçişleri** ince mor çizgilerle gösterilir. Sürüklediğiniz kenar yakındaki geçişe yapışır: giriş geçişin karesine, çıkış geçişten 2 kare önceye. Yapışmasın istiyorsanız Alt'a basılı tutun.
   - Dalga formu ffmpeg ile bir kez çıkarılır ve önbelleğe alınır. 15 dakikalık bir video için yaklaşık 1 saniye sürer.

   **Altyazı listesi** her satırı bir kart olarak gösterir: solda başlangıç zamanı, üstte küçük ve soluk orijinal, altında büyük çeviri. Zamanın altındaki turuncu nokta satırın kontrol beklediğini, renkli nokta konuşmacıyı gösterir. Listede bir satıra tıklayınca video o ana gider; metne çift tıklayınca (ya da yazmaya başlayınca) yerinde düzenlenir, Enter kaydeder.
   - Listenin üstündeki arama kutusu yazdığınızı içeren satırları gösterir. Yanındaki seçim, listede ve zaman çizelgesinde hangi çevirinin görüneceğini belirler.
   - **Tümü / Kontrol / Çevrilmemiş** süzgeçleri satırları daraltır; yanlarındaki sayılar güncel tutulur.

   Seçili satır açılır ve altında şunlar görünür:
   - orijinalin ve çevirinin okuma hızı, ayarlardaki sınırla birlikte;
   - satırdaki sorunlar: kural ihlalleri, şüpheli çeviri, emin olunmayan kelimeler (sorun yoksa bu bölüm görünmez).

   Açılan satırdaki düğmeler satırın cümlesiyle çalışır. Cümle birkaç satıra yayılıyorsa hepsi birlikte işlenir.
   - **Seçenekler**, üç farklı çeviri önerir; birine çift tıklayınca uygulanır.
   - **Yeniden çevir**, cümleyi önbelleğe bakmadan yeniden çevirir ve listeye yazar.
   - **Böl**, satırı ikiye böler (aşağıya bakın).

   Alternatifleri NLLB ışın aramasının en iyi adaylarından, yerel dil modeli ise farklı örneklemelerden üretir. DeepL tek bir taze çeviri döndürür. Bu işlemler proje dosyasını değiştirmez: sonuç listeye yazılır, kaydetmek size kalır.

   **Model bellekte kalır.** Alternatifler, Yeniden çevir, çevirileri kısaltma ve Bu aralığı yeniden çöz arka planda açık tutulan bir işçide çalışır. İlk istek modeli yükler (Whisper ya da yerel dil modeli); sonrakiler yükleme beklemez. Aralığı yeniden çözerken yalnızca o bölümün sesi okunur, videonun tamamı değil. Yerel dil modeli alternatifleri sırayla değil, sunucunun paralel yuvalarında aynı anda üretir.

   | 14 dk'lık video, RTX 3060 | İlk istek | Sonrakiler |
   |---|---|---|
   | Bu aralığı yeniden çöz (large-v3) | 5,5 sn | 0,5 sn |
   | Alternatifler (yerel dil modeli) | 4,5–6 sn | 1–2,5 sn |
   - Bellekte aynı anda tek model durur: Whisper ile yerel dil modeli arasında geçişte eskisi bırakılır.
   - Model 10 dakika kullanılmazsa, Çevir, transkript ya da dışa aktarma başlarken, hazırlık araçları açılırken ve uygulama kapanırken bırakılır; ekran kartı belleği o işe kalır.
   - İptal, işçiyi kapatır; sonraki istek modeli yeniden yükler.
   - Ekran kartı belleği azsa **Ayarlar → Transkript → Satır işlemlerinde modeli bellekte tut** seçeneğini kapatın; her istek eskisi gibi kendi sürecinde çalışır.

   **Yakma önizlemesi** (Araçlar → Yakma önizlemesi, Ctrl+P ya da yakma stilindeki **Önizle…** düğmesi) yakılmış altyazının videoda nasıl görüneceğini gösterir:
   - Kare, dışa aktarmadaki ASS dosyası ve ffmpeg `ass` filtresiyle üretilir. Font, boyut, satır sarma ve konum yakılmış videodakiyle aynıdır.
   - Zaman çubuğuyla ya da önceki/sonraki satır düğmeleriyle gezilir. Her kare yaklaşık 0,2 saniyede hazırlanır.
   - Dil, konum, renk, boyut, koyu kutu ve kelime vurgusu buradan değiştirilebilir; değişiklikler İş ayarları → Çıktılar'daki yakma ayarlarına da yazılır.

   **Kelime vurgusu** (yakma stilinde **Konuşulan kelimeyi vurgula**, dikey video profilinde açık): yakılmış altyazıda o an söylenen kelime başka renkte görünür; beyaz yazıda sarı, sarı yazıda beyaz.
   - **Orijinal dilde** Whisper'ın kelime zamanları kullanılır. Elle düzenlenmiş satırlarda kelime zamanları metne uymadığı için vurgu tahmin edilir.
   - **Çeviride** kelime zamanı yoktur: vurgu, satırın konuşma süresine kelime uzunluklarına göre yayılır. Japonca ve Çince gibi dillerde birim ifadedir. Bu yalnızca okuma temposunu izler; çeviride kelime sırası değiştiği için vurgulanan kelime o an söylenenin karşılığı olmayabilir.
   - Kelimeler arasındaki duraklamada vurgu bir önceki kelimede kalır. Satır kırma vurgudan etkilenmez, yazı yerinde durur.
   - Yalnızca yakılmış videoda vardır; .srt, .vtt ve gömülü altyazı biçimleri kelime vurgusu taşımaz.
   - **Ölçüm** (14 dk'lık İngilizce oyun videosu, 2373 kelime): aynı metinde tahmin gerçek kelime başına ortanca 104 ms uzak, kelimelerin %80'inde 250 ms içinde, %90'ında 360 ms içinde. Çeviride buna kelime sırası farkı eklenir.
   - Listedeki kaydedilmemiş düzenlemeler de önizlemede görünür.
   - Hücrelere çift tıklayarak metni ve zamanları düzeltebilirsiniz.
   - **Buraya satır ekle (Ctrl+N):** oynatma noktasına boş bir satır ekler ve yazmaya açar; tanımanın kaçırdığı cümleler içindir. Satır en çok 2 sn'dir ve sonraki satıra taşmaz. Zaman çizelgesinde boş yere, seçili aralığa ya da olası atlanmış konuşmaya sağ tıklayarak da eklenir. Komşu satırlar arasında en az 0,3 sn boşluk gerekir.
   - **Altyazıları kaydır (Ctrl+T):** bütün satırları ya da seçili satırdan sonrasını ± saniye kaydırır. **Seçili satırı oynatma noktasına getir** gereken süreyi kendisi hesaplar. Tek adımda geri alınır.
   - **Satırı böl (Ctrl+B):** seçili satırı bölmek içindir; satır seçili değilse oynatma noktasındaki satır bölünür. Bölme yeri şöyle seçilir:
     - oynatma noktası satırın içindeyse oraya en yakın kelime sınırı;
     - değilse ortaya en yakın sınır, noktalamadan sonrası tercih edilir.

     Zaman çizelgesinde bir satıra sağ tıklayıp **Satırı burada böl** de denebilir. Kelime zamanları varsa iki parça kendi kelimelerinin zamanlarını alır. Metni elle düzeltilmiş satırda zaman, metnin oranına göre bölünür. Kelimeler ortasından (ör. "Çin'in"), Japonca ve Çince de ifade ortasından bölünmez. Çeviri aynı oranla ikiye ayrılır ve yeniden çevrilecek olarak işaretlenir. **Sonraki satırla birleştir** (Ctrl+M) bunun tersidir.
   - Orijinal metni düzelttiğiniz satır ikinci adımda yalnızca kendisi yeniden çevrilir.
   - Zamanın altında turuncu nokta olan satırlar satır uzunluğu ya da okuma hızı sınırını aşıyor olabilir; satırı seçince ya da fareyle metnin üzerine gelince ayrıntı görünür.
   - **Altı dalgalı kırmızı çizili kelimeler:** Whisper bu kelimelerden emin değil. Ölçüm setinde bu kelimelerin yaklaşık dörtte biri gerçekten hatalıydı, yani ortalamanın 8 katı. Dinleyip kontrol edin.
   - **F8 / Shift+F8:** kontrol bekleyen sonraki ya da önceki satıra gider. Kontrol bekleyenler kural aşan, emin olunmayan kelime içeren, sözlük terimi kullanılmamış ya da yeniden çevrilecek satırlardır. Sayıları başlıktaki durum etiketinde ve **Kontrol** süzgecinde görünür.
   - **Şüpheli çeviriler** de kontrol bekler. Ayrıntı, satırı seçince görünür. Şüpheli sayılan satırlar:
     - kaynakla aynı kalmış, yani çevrilmemiş görünen satır;
     - aynı ifadenin art arda tekrarlandığı satır (model döngüsü);
     - önceki satırla aynı çeviriyi almış satır;
     - kaynağa göre çok uzun ya da çok kısa çeviri;
     - hedef dilin yazı sisteminde olmayan çeviri.

     Bu kontroller ölçüm setindeki 120 insan çevirisinde ve mevcut projelerdeki 327 satırda hiç yanlış alarm vermedi.
5. **Proje sözlüğü** (sol şeritteki kitap simgesi ya da ⋯ menüsü): özel isim ve terimlerin hedef dildeki karşılıkları.
   - Örnekler: "cluster → küme" ya da "YouTube → YouTube" (çevrilmesin).
   - DeepL ve yerel dil modeli sözlüğü çeviride uygular. NLLB uygulayamaz; karşılığın kullanılmadığı satırlar işaretlenir.
   - **Ortak sözlük** (Düzen → Ortak sözlük…) bütün projelerde geçerlidir: dizi karakterleri, yer adları, marka adları. Aynı terim proje sözlüğünde de varsa projedeki geçerlidir. İki sözlük penceresinde de **İçe aktar / Dışa aktar** var: JSON (`{"tr": {"スバル": "Subaru"}}`) ya da iki sütunlu metin (`kaynak<TAB>karşılık`, `kaynak;karşılık` veya `kaynak,karşılık`; seçili hedef dile eklenir). Excel'in kaydettiği CSV dosyaları da okunur. Örnek: [ornekler/sozluk-rezero.json](ornekler/sozluk-rezero.json) (Re:Zero, 59 terim, Türkçe ve İngilizce).
   - Kaynak terimler, bir sonraki transkriptte konuşma tanımaya ipucu olarak da verilir.
   - Sözlük değişince, değişen terimleri içeren satırlar yeniden çevrilmek üzere işaretlenir.
   - **Terim öner…** (iki sözlük penceresinde de): transkriptte en az iki satırda geçen adları listeler. Seçtiğiniz terimler sözlüğe eklenir.
     - **Hangi terimler:** Boşluklu dillerde cümle ortasında hep büyük harfle yazılan kelimeler ve bunların dizileri ("Hollow Knight"), kısaltmalar (TNT) ve karışık yazımlar (iPhone). Japoncada katakana kelimeler. Transkriptte de geçen video etiketleri. Sözlükte zaten olan terimler önerilmez.
     - **Karşılık:** terimin geçtiği satırların çevirisinde tutarlı olarak görülen ad. Bu, çevirinin adı **şu an nasıl yazdığıdır**, doğru yazım olmayabilir: anime setinde çeviri ラインハルト'ı "Linhart", エルザ'yı "Elza" yazmıştı. Karşılığı düzeltip ekleyin; terimi içeren satırlar yeniden çevrilmek üzere işaretlenir.
     - **Tutarsız yazım (turuncu):** aynı ad çeviride farklı yazılmışsa ("Felt" ×1, "Ferth" ×1) gösterilir ve listenin başına gelir.
     - **Karşılık boş kalırsa:** çeviri yoktur ya da terim ad değildir. Japoncada karşılık katakananın okunuşuna benzemelidir. Benzemiyorsa (ツラ → "Gerçek") kelime çevrilmiştir. Bu terimler işaretsiz gelir ve listenin sonundadır.
     - **Ölçüm:** 6 anime bölümünde, Re:Zero ortak sözlüğünde olup bölümde en az iki satırda geçen 6 addan 5'i önerildi. Kaçan 魔女教 kanjiyle yazılır; kanji terimler önerilmez. Sözlükte olmayan 5 önerinin ikisi ad (アナ, ドナ), ikisi dizinin kendi terimi (リンガ, バンカイ). Sıradan kelime olan tek öneri ツラ ("surat"), o da boş karşılıkla listenin sonunda kaldı. Skywars videosunda (351 satır) öneriler Skywars, TNT ve YouTuber oldu.
6. **Linkten indirilen videolar:** başlık, açıklama ve etiketler videonun yanına (`video.mp4.bilgi.json`) kaydedilir.
   - Başlık ve etiketlerdeki isimler konuşma tanımaya ipucu olur.
   - Başlık ve açıklama DeepL'e çeviri bağlamı olarak gönderilir; bağlam ücretlendirilmez.
   - **Ayarlar → Transkript** bölümünden kapatılabilir.
7. **Konuşmacılar:** diyalog, röportaj ve podcast gibi videolarda kimin konuştuğu bulunabilir.
   - **Açmak için:** **İş ayarları → Tanıma**'da **Konuşmacıları ayır** işaretlenir. Konuşmacı sayısını biliyorsanız yanına girin; boş bırakılırsa (**Otomatik**) sayı kendiliğinden bulunur.
   - **Ne değişir:** transkriptten sonra konuşmacılar ayrılır ve konuşan değişince yeni altyazı satırı başlar. İki kişinin sözleri aynı satıra düşmez, çeviri birimleri de konuşmacı değişiminde bölünür.
   - **Hız ve indirme:** işlemcide çalışır, 1 saatlik videoya ~5–6 dakika ekler. İlk kullanımda ~36 MB model indirilir.
   - **Kişi sayısı:** biliyorsanız girin. Otomatik sayım sohbetlerde isabetli, kalabalık toplantılarda ise az konuşan 1–3 kişiyi fazladan ayrı konuşmacı sayabilir. Bu satırların konuşmacısını açılan satırdan düzeltebilirsiniz.
   - **Görünüm:** konuşmacılar listede zamanın altında ve zaman çizelgesinde renkle gösterilir. Seçili satırın altında açılan bölümden konuşmacı değiştirilebilir.
   - **Adlar:** **Düzen → Konuşmacı adları…** ile konuşmacılara ad verilir.
   - **Altyazıda gösterim:** Çıktılar bölümündeki **Konuşmacılar** seçimiyle belirlenir; varsayılan tiredir. İşaret yalnızca konuşan değiştiğinde konur.
     - tire: `- Evet, gelirim.`
     - ad: `Ayşe: Evet, gelirim.`
     - gösterme
   - **Var olan projeler:** **Düzen → Konuşmacıları ayır**, satırları bölmeden her satıra konuşanı atar.

8. **Japonca videolar (anime, dizi, oyun):**
   - **Çeviri:** Japonca kaynakta **yerel dil modeli (Hy-MT3)** NLLB'den belirgin şekilde iyidir ve sözlüğü uygular. NLLB seçiliyken motor notu bunu hatırlatır. Karakter adları için ortak sözlüğe dizinin adlarını ekleyin.
   - **Satır bölme:** Japonca, Çince ve Taycada satırlar artık kelime ortasından değil ifade sınırlarından bölünür (BudouX + satır başı/sonu kuralları). Noktalama olmayan Japonca transkriptte cümle sonları duraklama ve cümle sonu eklerinden çıkarılır.
   - **Emin olunmayan kelimeler:** bu dillerde ifade düzeyinde işaretlenir; eskiden Japonca satırların neredeyse hepsi işaretleniyordu.

**Otomatik kaydetme:** kaydedilmemiş değişiklik varken proje 2 dakikada bir **kurtarma kopyasına** yazılır (`%LOCALAPPDATA%\OtoVideoAltyazi\kurtarma`). Proje dosyasının kendisine dokunulmaz; değişiklikleri kaydetmeden bırakma seçeneğiniz korunur.
- Uygulama çöker ya da bilgisayar kapanırsa sonraki açılışta "Kaydedilmemiş çalışma bulundu" sorulur: **Geri yükle** kopyayı düzenleyicide açar (kaydetmek için Ctrl+S), **Kopyayı sil** atar, **Sonra** bırakır; o proje açılınca yeniden sorulur.
- Proje kaydedilince, değişiklikler bilerek atılınca ("Kaydetme") ya da geri alınarak kaydedilmiş hâle dönülünce kopya silinir. Proje dosyası kopyadan sonra kaydedilmişse eski kopya kendiliğinden silinir.
- **Ayarlar → Klasörler ve kaydetme:** aralık (1–60 dk, 0 kapalı) ve **Kurtarma kopyası yerine projenin kendisini kaydet** (açıksa aynı aralıkla Ctrl+S gibi kaydeder).

**Bul / değiştir:** **Ctrl+F** listenin üstünde arama çubuğunu, **Ctrl+H** değiştirme satırıyla birlikte açar; **Esc** kapatır.
- Eşleşmeler listede sarı, şimdiki eşleşme turuncu vurgulanır. **Enter / F3** sonrakine, **Shift+Enter / Shift+F3** öncekine gider; seçilen satır videoda da açılır. Yazdıkça seçili satırdan itibaren ilk eşleşmeye gidilir.
- **Seçenekler:** büyük/küçük harf (Aa), tam kelime, düzenli ifade (.*; değiştirmede `\1` gruplara karşılık gelir) ve kapsam (her ikisi, orijinal, çeviri). Çeviri, listede gösterilen dildir. Büyük/küçük harf duyarsız aramada "istanbul" "İSTANBUL"u, "ılık" "ILIK"ı bulur.
- **Değiştir** şimdiki eşleşmeyi değiştirip sonrakine geçer; **Tümünü değiştir** bütün eşleşmeleri tek adımda değiştirir. İkisi de **Ctrl+Z** ile geri alınır.
- Elle düzenlemedeki gibi: değişen orijinalin çevirisi (aynı satırın çevirisi de değişmediyse) yeniden çevrilecek sayılır ve kelime zamanları silinir; değişen çeviri güncel sayılır.

**Geri al / yinele:** listedeki ve zaman çizelgesindeki her düzenleme **Ctrl+Z** ile geri alınır, **Ctrl+Y** (ya da Ctrl+Shift+Z) ile yinelenir. Düzen menüsü, geri alınacak adımı adıyla gösterir ("Geri al: 3. satırın metni").
- **Kapsam:** metin, çeviri ve zaman düzeltmeleri, bul/değiştir, çizelgede sürükleme, satır silme, bölme ve birleştirme, konuşmacı değişikliği, uygulanan alternatif çeviri, çevirileri kısaltma, aralık yeniden çözme, sözlük ve konuşmacı adları. **Çevir** ve **Konuşmacıları ayır** sonuçları da tek adım olarak geri alınır; iş sürerken yaptığınız düzenlemeler bu adımla geri gelir.
- **Sınır:** en çok 100 adım geri alınır. Başka bir proje açmak ya da transkripti yeniden çıkarmak geçmişi sıfırlar.
- **Kaydetme:** kaydedilmiş hâle geri dönülünce proje değişmemiş sayılır; başlıktaki * kalkar.

### Sahne geçişlerine hizalama

Geçişten birkaç kare önce ya da sonra başlayan veya biten altyazı, göz kırpması gibi algılanır; izleyici aynı satırı yeniden okur. Netflix ve BBC kılavuzları bu yüzden altyazıyı geçişe hizalamayı ister. Uygulama bunu kendiliğinden yapar:

- Geçişler transkriptle aynı anda aranır: ffmpeg görüntüyü işlemcide küçültülmüş olarak çözer, Whisper ekran kartında çalışır. 2,5 dakikalık bir anime bölümünde transkript 44 sn yerine 49 sn sürdü. Tek başına arama 1080p'de gerçek zamanın ~30 katı hızındadır (24 dk'lık bölüm ~50 sn). Sonuç önbelleğe alınır.
- **Giriş** geçişten en çok 0,5 sn sonraysa geçişe öne alınır, en çok 0,3 sn önceyse geçişe kadar geciktirilir.
- **Çıkış** geçişe 0,5 sn'den yakınsa geçişten 2 kare önceye çekilir ya da uzatılır.
- Konuşma kesilmez, satırlar üst üste binmez, en kısa süre kuralı korunur. Bunlardan birini bozacak hizalama yapılmaz; konuşma geçişin üzerinden sürüyorsa çıkış yerinde kalır.
- Zamanlar santisaniyeye aşağı yuvarlanır. Böylece SRT, VTT ve ASS'te aynı kareye düşer, giriş geçiş karesinden geç kalmaz.
- Eşik ve ayıklama, oyun ve anime videolarından örnek karelere bakılarak seçildi. Hızlı kamera dönüşleri, karakter hareketleri ve yarım saniyede birçok "geçiş" üreten yakınlaştırma ya da parlama efektleri geçiş sayılmaz. Geçişler yalnızca parlaklıktan bulunur: aynı parlaklıktaki iki renk arasındaki kesme görülmez.
- Ölçüm (Aralık 2026): geçişe birkaç kare kala başlayan satır 14 dk'lık bir oyun videosunda 75'ten 29'a, 9 anime bölümünde 37'den 6'ya indi. Geçişe yakın biten satır oyun videosunda 83'ten 69'a, anime'de 40'tan 17'ye indi. Kalan çıkışlarda ya konuşma geçişin üzerinden sürüyor ya da geçiş zaten sonraki satırın içinde (yani satır geçişi kesmiyor). Hiçbir satırda konuşma kesilmedi, çakışma oluşmadı.
- **Düzen → Sahne geçişlerine hizala** var olan projeye uygular (geçişler aranmadıysa önce arar); **Ctrl+Z** ile geri alınır.
- Kapatmak için: **Ayarlar → Transkript → Altyazıları sahne geçişlerine hizala**.
- Ölçüm setindeki hayran altyazıları geçişlere göre değil konuşmaya göre zamanlanmış. Bu yüzden hizalama "insan zamanlamasına benzerlik" ölçütünü değiştirmez; amacı algıdır.

### Uzun çevirileri kısaltma

Çeviri çoğu zaman kaynaktan uzundur. Okuma hızını ya da satır sınırını aşan altyazı ekrandan okunmadan kalkar. **Düzen → Uzun çevirileri kısalt…** bu çevirileri kısaltır:

- **Kapsam:** görüntülenen çeviri dilinde sınırı aşan cümlelerin hepsi. Birden çok satır seçiliyse yalnızca onları içeren cümleler. Orijinali sonradan değişmiş satırlar atlanır; önce yeniden çevrilmeleri gerekir.
- **Nasıl:** yerel dil modeline orijinal konuşma, bugünkü çeviri ve karakter sınırı verilir. Model birkaç kısa biçim önerir. Sınıra sığanlardan en uzunu seçilir, yani anlamı en çok koruyanı. Sığmazsa en kısası bir kez daha kısaltılır.
  - Kullanılmış sözlük karşılıkları kısaltmada da korunur.
  - Metni yarıdan fazla atan sonuçlar ve neredeyse hiç kısalmayanlar elenir.
  - Sonuç, cümlenin satırlarına her satırın okuma süresine göre dağıtılır.
- **Yalnızca dağılım bozuksa:** cümle toplamda sığıyor ama bir satıra fazla düşmüşse, model kullanılmaz; metin satırlara yeniden dağıtılır.
- **Önizleme:** öneriler eski ve yeni hâliyle listelenir, uzunluk ve sınır yanında gösterilir. Kısaltma bazen anlamı değiştirir ya da bozuk cümle kurar; uygulamadan önce okuyun. Öneriyi tabloda düzeltebilir, istemediklerinizin işaretini kaldırabilirsiniz. **Uygula** işaretlileri tek adımda yazar, **Ctrl+Z** geri alır.
- **Motor:** çeviri motoru DeepL ya da NLLB olsa da kısaltma yerel dil modeliyle yapılır (Araçlar → Yerel dil modelini hazırla). Ayarlardaki model kullanılır.
  - Ölçümde (24 cümle) çeviriye özel Hy-MT3 bu "yeniden yaz" istemiyle 14 cümleyi sınıra indirdi, genel amaçlı Qwen3.5 15'ini. Hy-MT3'ün Türkçesi çoğu zaman daha doğaldı ve çeviri için zaten yüklü olduğundan ikinci bir model yüklenmez.
  - Daha basit yollar yetmedi: aynı çeviriden 8 örnek alıp en kısasını seçmek 6, çeviri istemine sınır eklemek 9 cümleyi sınıra indirdi.
- **Ölçüm (Aralık 2026):**
  - 14 dk'lık oyun videosu, Hy-MT3, RTX 3060: sınırı aşan 132 cümlenin 122'si için öneri geldi. 112'si artık sığıyor, 7'si yalnızca yeniden dağıtıldı. Çeviri ortalama %34 kısaldı, işlem 90 sn sürdü.
  - Örnekleri tek tek okuduğumda çoğu doğruydu ("Göğüs zırhına ihtiyacımız var mı?" → "Göğüs zırhı mı?"). Birkaçında nüans kaybı ya da uydurma vardı. Bu yüzden öneriler önizlemesiz uygulanmaz.

### Hazır altyazıları kullanma

Videonun insan yapımı bir altyazısı varsa konuşma tanımadan daha doğrudur. Uygulama onu transkript yerine kullanabilir, sonra çevirip dışa aktarabilir ya da yakabilirsiniz.

- **Dosyadan:** video açıkken **Dosya → Altyazı dosyasını içe aktar…** (**Ctrl+I**) ya da .srt, .vtt, .ass veya .ssa dosyasını pencereye sürükleyin.
  - Altyazının dili sorulur. Dosya adındaki koddan (`video.ja.srt`) ya da yazı sisteminden (Japonca, Korece, Rusça, Türkçe harfler…) tahmin edilip önceden seçilir.
  - ASS dosyalarındaki tabela, başlık kartı, jenerik, karaoke ve yorum satırları alınmaz; aynı satırın katman kopyaları bir kez alınır. "(Gülüşmeler)" gibi ses notları altyazının parçası sayılıp korunur.
  - Kodlama UTF-8, UTF-16 ya da Windows-1254 (eski Türkçe altyazılar) olabilir.
  - Açık projeyle aynı dildeyse satırlar değişir ve **Ctrl+Z** ile geri alınır. Eski çeviriler eski satırlara göre olduğu için bırakılır; Çevir yeni satırları çevirir. Sözlük korunur.
  - Satırların kelime zamanları yoktur. Düzenleme, bölme (metin uzunluğuna göre), birleştirme, çeviri, kısaltma ve dışa aktarma bunlarla da çalışır.
- **Linkten indirirken:** video kendi dilinde insan yapımı bir altyazıyla yayınlanmışsa (ör. YouTube'da yükleyicinin eklediği) o altyazı da indirilir ve Transkript konuşma tanıma yerine onu kullanır. Günlükte "hazır altyazı kullanıldı" yazar.
  - Videonun dili, kaynak dil seçiliyse o, "Otomatik" ise sitenin bildirdiği dildir. Dili bilinmeyen videolarda altyazı alınmaz, çünkü başka bir dile çeviri olabilir.
  - YouTube'un otomatik altyazıları konuşma tanımayla üretildiği için alınmaz.
  - Videonun yanındaki başka altyazı dosyaları kendiliğinden kullanılmaz (uygulamanın kendi çıktıları da olabilir); onları içe aktarın.
  - Kapatmak için **Ayarlar → Transkript → Linkteki videonun hazır altyazısını kullan**, komut satırında `--no-existing-subs`.

Çalışmanız `video.altyazi.json` proje dosyasına kaydedilir (**Ctrl+S**). Aynı videoyu yeniden açtığınızda kaldığınız yerden devam edebilirsiniz. Transkripti yeniden çıkarmak sözlüğü ve video bilgisini korur.

- **Video taşındıysa:** proje ve video birlikte taşındıysa video yeni yerinde kendiliğinden bulunur. Yalnızca video taşındıysa ya da adı değiştiyse önizlemedeki **Videonun yerini göster…** düğmesiyle (ya da Dosya menüsünden) seçin; süresi farklıysa uygulama uyarır. Altyazılar korunur; yeni yer kaydedince (Ctrl+S) dosyaya yazılır.
- **Dosya pencereleri** son kullanılan klasörde, ilk kullanımda Videolar klasöründe açılır.
- **Eski proje saklanır:** Daha önce işlenmiş bir video yeniden işlenirse (düzenleyicide, kuyrukta ya da komut satırında) eski proje `video.onceki.altyazi.json` adıyla yanına kopyalanır; elle yaptığınız düzenlemeler kaybolmaz. Sonuç eskisiyle aynıysa kopya bırakılmaz.
- **İş sürerken:** Transkript, çeviri ya da konuşmacı ayrımı sürerken satırlar düzenlenemez ve başka video açılamaz; iş bitince ya da iptal edilince açılır. Ana ekranda **Başlat**'a basarsanız video iş kuyruğuna eklenebilir.

### Komut satırı

```powershell
# Tam akış: transkript → Türkçe ve Almanca çeviri → srt + gömülü video
.\.venv\Scripts\otoaltyazi run "C:\Videolar\sunum.mp4" --to tr,de --outputs srt,soft

# Linkten, DeepL ile, yakılmış altyazılı video
.\.venv\Scripts\otoaltyazi run "https://www.youtube.com/watch?v=..." --to tr --engine deepl --outputs srt,hard

# Dikey video profiliyle (kısa satırlar, yakılmış altyazı, kelime vurgusu)
.\.venv\Scripts\otoaltyazi run "C:\Videolar\kisa.mp4" --to tr --profile dikey

# Çift dilli .srt ve stilli .ass (Türkçe + orijinal)
.\.venv\Scripts\otoaltyazi run "C:\Videolar\sunum.mp4" --to tr --outputs srt,ass --bilingual

# Yakılmış altyazıda konuşulan kelimeyi vurgulamak (başka profillerde)
.\.venv\Scripts\otoaltyazi run "C:\Videolar\sunum.mp4" --outputs hard --highlight-words

# Adım adım
.\.venv\Scripts\otoaltyazi transcribe video.mp4
.\.venv\Scripts\otoaltyazi translate --project video.altyazi.json --to tr
.\.venv\Scripts\otoaltyazi export --project video.altyazi.json --outputs srt,vtt

# Konuşmacı ayrımıyla (sayı verilmezse kendiliğinden bulunur), konuşan değişince "Ad: …"
.\.venv\Scripts\otoaltyazi run röportaj.mp4 --to tr --speakers 2 --speaker-style name
# Var olan projeyi bölmeden etiketlemek
.\.venv\Scripts\otoaltyazi speakers --project video.altyazi.json

# Bir aralığı VAD'sız yeniden çözmek (atlanmış bağırma, kısa söz); --dry-run projeyi değiştirmez
.\.venv\Scripts\otoaltyazi retranscribe --project video.altyazi.json --start 1:23.5 --end 1:31 --dry-run
.\.venv\Scripts\otoaltyazi retranscribe --project video.altyazi.json --start 83.5 --end 91 --whisper large-v3

# Var olan projeyi sahne geçişlerine hizalamak; transkriptte hizalamayı kapatmak
.\.venv\Scripts\otoaltyazi shots --project video.altyazi.json
.\.venv\Scripts\otoaltyazi transcribe video.mp4 --no-shots

# Hazır altyazıdan proje (transkript yerine), sonra çeviri ve dışa aktarma
.\.venv\Scripts\otoaltyazi import-subs video.en.srt --media video.mp4
.\.venv\Scripts\otoaltyazi translate --project video.altyazi.json --to tr

# Olası atlanmış konuşma işaretlerini ses sınıflandırıcıyla puanlamak; transkriptte kapatmak
.\.venv\Scripts\otoaltyazi suspects --project video.altyazi.json
.\.venv\Scripts\otoaltyazi transcribe video.mp4 --no-classify

# Okuma hızını aşan Türkçe çevirileri kısaltmak: önce önerileri görmek, sonra yazmak
.\.venv\Scripts\otoaltyazi shorten --project video.altyazi.json --lang tr
.\.venv\Scripts\otoaltyazi shorten --project video.altyazi.json --lang tr --rows 12-18 --apply
```

Tüm seçenekler için `otoaltyazi run --help` komutunu çalıştırın.

### Çıktı dosyaları

Çıktılar varsayılan olarak videonun klasörüne yazılır; bu klasör ayarlardan değiştirilebilir.

Video çıktıları önce `….yarim.mp4` adıyla yazılır ve bitince asıl adını alır; iptal, hata ya da uygulamayı iş sürerken kapatmak eski çıktıyı bozmaz ve yarım dosya bırakmaz. Eski çıktı o sırada başka bir programda açıksa yenisi `… (2).mp4` adıyla yazılır. Yalnızca ses içeren dosyalarda yakılmış video atlanır, öteki çıktılar yazılır.

| Dosya | İçerik |
|---|---|
| `video.tr.srt`, `video.tr.vtt` | Altyazı dosyaları. Oynatıcılar aynı adlı altyazıyı otomatik açar. |
| `video.altyazili.mp4` / `.mkv` | Gömülü altyazı izleri, her dil için ayrı. Görüntü yeniden kodlanmaz. |
| `video.tr.ass` | Stilli altyazı: yakma stiliyle (font, video boyutuna göre yazı boyu, konum, renk, kutu, kelime vurgusu). mpv, VLC ve MPC-HC gibi oynatıcılar videoyu yeniden kodlamadan yakılmış hâline benzer gösterir. |
| `video.tr.yakilmis.mp4` | Altyazı görüntüye işlenmiş video. Mümkünse NVIDIA NVENC ile kodlanır. |
| `video.tr+en.srt` (çift dilli) | Çeviri ile orijinal birlikte; dosya adında önce çeviri, sonra orijinal dili. |

**Çift dilli altyazı** (Çıktılar → **Çift dilli**, komut satırında `--bilingual`): hedef dillerin altyazısı orijinal metinle birlikte yazılır. Dil öğrenmek ya da çeviriyi orijinalle karşılaştırmak için kullanışlıdır.
- .srt ve .vtt'de üstte italik orijinal, altta çeviri. .ass'te, yakılmış videoda ve yakma önizlemesinde orijinal çevirinin hemen üstünde, %80 boyutta ve açık mavi; üst konumda sıra korunur (orijinal üstte).
- Her dil kendi satır kurallarıyla kırılır; çevirisi bir önceki satıra katılmış satırların orijinali de oraya eklenir.
- Gömülü altyazıda çift dilli iz "Türkçe + İngilizce" adıyla eklenir. Kaynak dildeki tek dilli altyazı ayarlardaki seçeneğe göre ayrıca yazılır.
- Kelime vurgusu çift dilli altyazıda kullanılmaz.
- Satır başına yazı iki katına çıkar; okuma hızı sınırları yalnızca çeviriye göre denetlenir.

## DeepL

1. [deepl.com/pro-api](https://www.deepl.com/pro-api) adresinden ücretsiz bir API anahtarı alın (ayda 500.000 karakter).
2. Anahtarı uygulamada **Araçlar → Ayarlar → Çeviri** bölümüne girin.
   - Anahtar Windows Kimlik Bilgisi Yöneticisi'nde saklanır, hiçbir dosyaya yazılmaz.
   - Komut satırında bunun yerine `DEEPL_AUTH_KEY` ortam değişkeni de kullanılabilir.

**Ayarlar → Çeviri** bölümündeki DeepL seçenekleri:

- **Model:** varsayılan "yeni nesil", DeepL'in daha kaliteli modelidir. Dil desteklemiyorsa DeepL kendisi klasik modele geçer. Klasik model daha hızlıdır.
- **Ek talimatlar:** satır başına bir talimat, en çok 10 tane. Örnekler: "Kısa ve doğal konuşma dili kullan.", "Ürün adlarını çevirme." Yalnızca yeni nesil model uygular.
- **Hitap:** resmi (siz) ya da samimi (sen). Destekleyen dillerde uygulanır.

DeepL bir seçeneği kabul etmezse uygulama o seçenek olmadan devam eder ve bunu günlüğe yazar. Proje sözlüğü DeepL'de ayrı bir sözlük olarak oluşturulur ve sonraki çevirilerde yeniden kullanılır. Aynı dil yönündeki eski sözlükler silinir.

Çeviriler önbelleğe alınır; aynı metin aynı seçeneklerle ikinci kez DeepL'e gönderilmez. Hitap, model, talimat, bağlam ya da sözlük değişirse yeniden çevrilir.

## Yerel dil modeli

Çevirinin büyük bir dil modeliyle bilgisayarınızda yapılmasıdır; internet ve API anahtarı gerekmez. Varsayılan model Tencent **Hy-MT3-7B**'dir: çeviriye özel eğitilmiş, Türkçe dahil 102 dili destekler, Apache-2.0 lisanslıdır. Model, [llama.cpp](https://github.com/ggml-org/llama.cpp)'nin `llama-server` programıyla ayrı bir süreçte çalışır.

**Kurulum:** uygulamada **Araçlar → Yerel dil modelini hazırla** (ya da kurulum sihirbazındaki **Şimdi hazırla…**). Aynı iş için proje klasöründe şu da çalıştırılabilir:

```powershell
.\.venv\Scripts\python scripts\llm_hazirla.py
```

- llama.cpp'nin resmi Windows CUDA derlemesini (~377 MB) GitHub'dan indirir, SHA-256 özetini doğrular ve `models\llama.cpp` klasörüne açar. Sistem kurulumu yapılmaz.
- Sanal ortama CUDA çalışma zamanını (`nvidia-cuda-runtime-cu12`, ~4 MB) kurar.
- Modeli (`Hy-MT3-7B-Q4_K_M.gguf`, ~5,2 GB) `models\llm` klasörüne indirir.
- Başka bir model: `--model Qwen3.5-9B-Q4_K_M.gguf`. Bilinen modeller: `--liste`. `models\llm` klasörüne koyduğunuz başka GGUF dosyaları da ayarlarda listelenir.

**Kullanım:**
- Model hazırsa **varsayılan çeviri motoru** yerel dil modelidir, değilse NLLB.
  - Betik bittiğinde motor NLLB ise yerel dil modeline geçirilir. DeepL seçiliyse dokunulmaz.
  - Daha önce kaydedilmiş ayarlarda motor NLLB ise bir kez yerel dil modeline geçilir. Sonradan arayüzden NLLB'yi seçerseniz seçiminiz korunur.
  - `otoaltyazi bench` karşılaştırılabilir kalsın diye her zaman NLLB ile başlar; yerel model için `--engine llm` verin.
- Arayüzde motor, **İş ayarları → Çeviri**'den değiştirilir. Model **Ayarlar → Çeviri** bölümünden değiştirilir.
- Komut satırında: `--engine llm`, başka bir model için `--llm-model Qwen3.5-9B-Q4_K_M.gguf`.
- Sistem kontrolü (`doctor`) motor seçiliyken kısa bir deneme çevirisi yapar.

**Nasıl çalışır:**
- Ardışık en çok 8 cümle birimi tek istekte, numaralı satırlar olarak çevrilir. Model böylece satırları birbirinin bağlamı olarak görür; bloktan önceki iki ve sonraki bir birim de bağlam olarak verilir.
- Yanıt sıkı biçimde ayrıştırılır. Satır sayısı, sırası ya da uzunluğu tutmazsa o blok birim birim yeniden çevrilir; komşu birimler yine bağlam olarak verilir.
- Proje sözlüğündeki terimler, geçtikleri bloklarda isteme eklenir. **Ayarlar → Transkript** bölümünde video bilgisi açıksa video başlığı ve açıklaması da arka plan bilgisi olarak verilir.
- Çözümleme deterministiktir (sıcaklık 0, sabit tohum). Dört istek aynı anda işlendiği için aynı metin çok nadiren biraz farklı çevrilebilir.
- Çeviriler önbelleğe alınır. Model, istem sürümü, sözlük ya da video bilgisi değişirse yeniden çevrilir.
- Sunucu çeviri bitince kapanır, ekran kartı belleğini bırakır. İşlem iptal edildiğinde de kapanır. Günlüğü: `%LOCALAPPDATA%\OtoVideoAltyazi\logs\llama-server.log`.

**Kaynak kullanımı (RTX 3060 12 GB):**
- Ekran kartında ~6,3 GB bellek kullanır. Whisper modeli çeviriden önce bellekten çıkarılır.
- NLLB'den ~7 kat yavaştır: ölçüm setinde yönlerden biri 20–31 sn sürer, NLLB'de 4–5 sn. 14 dakikalık bir videonun çevirisi ~40 sn sürdü.
- Ekran kartı yoksa ya da cihaz olarak CPU seçiliyse işlemcide çalışır, ama çok yavaştır.

## Kalite ölçümü

`otoaltyazi bench` komutu transkript ve çeviri kalitesini sabit bir setle (Google FLEURS) ölçer. Varsayılanlar bu ölçümlerle seçildi. RTX 3060'ta özet:

| Ne | Sonuç |
|---|---|
| Kelime hatası (large-v3), İngilizce / Türkçe | %3,4 / %4,0 |
| Altyazı başlangıcının konuşmaya uzaklığı, ortanca (İngilizce / Türkçe) | 82 / 46 ms |
| Transkript hızı | gerçek zamanın ~39 katı |
| İngilizceden Türkçeye çeviri (chrF): NLLB 1.3B / Hy-MT3-7B | 66,4 / 69,6 |

Bütün ölçümler, denenip bırakılan seçenekler ve sınırlar: [docs/olcumler.md](docs/olcumler.md). Seti hazırlama ve kendi videolarınızı ekleme: [olcum/README.md](olcum/README.md).

## Notlar

- **NLLB-200 lisansı (CC-BY-NC 4.0)** yalnızca ticari olmayan kullanıma izin verir. Hy-MT3 ve Qwen3.5 modelleri Apache-2.0, llama.cpp MIT lisanslıdır.
- **yt-dlp** siteler değiştikçe güncellenmelidir. Uygulamada **Araçlar → yt-dlp'yi güncelle**: yeni sürüm PyPI'den kurulur (~3 MB). Uygulamayı yeniden başlatmak gerekmez; sonraki indirme yeni sürümü kullanır.
  - Sistem kontrolü 60 günden eski sürümde uyarır ve aynı yerden **yt-dlp'yi güncelle** düğmesini gösterir.
  - Linkten indirme gizli/kaldırılmış video ya da ağ sorunu dışında bir nedenle başarısız olursa hata iletisi de güncellemeyi önerir.
  - Komut satırında: `.\.venv\Scripts\python -m otoaltyazi.ytdlp_update` (ya da `pip install -U yt-dlp`).
  - Uygulamanın yeni bir sürümü kurulduğunda paketteki yt-dlp sürümü temiz kurulur; daha eskiyse sistem kontrolü yeniden güncellemeyi önerir.
  - YouTube için [Deno](https://deno.com) gerekebilir; sistem kontrolü bunu da bildirir. Yalnızca indirme hakkınız olan içerikleri indirin.
- **Dosya konumları** (klasör adı uygulamanın eski adı OtoVideoAltyazı'dan kalmadır; değişmediği için eski ayarlar ve modeller korunur):
  - Ayarlar: `%APPDATA%\OtoVideoAltyazi\settings.json`; ortak sözlük: `%APPDATA%\OtoVideoAltyazi\ortak_sozluk.json`
  - Günlük ve önbellek: `%LOCALAPPDATA%\OtoVideoAltyazi` (kalıcı işçinin günlüğü `logs\kalici-isci.log`)
  - Modeller: `models\`
- **GPU sorunları:** CUDA kütüphaneleri yüklenemezse uygulama otomatik olarak işlemciye geçer. Nedenini **Araçlar → Sistem kontrolü** gösterir.

## Geliştirme

```powershell
.\.venv\Scripts\python -m pytest            # birim ve arayüz testleri
.\.venv\Scripts\python -m pytest -m e2e     # uçtan uca test (ffmpeg, Whisper ve NLLB gerekir)
.\.venv\Scripts\python -m pip install -e ".[bench]"   # ölçüm komutu için (jiwer, sacrebleu)
```

**Arayüz kodu** (`src/otoaltyazi/ui`): ana pencere `MainWindow` (`main_window.py`) arayüzü kurar, iş ayarlarını, ana ekranı, sürükle-bırakı ve kapanışı yönetir. Görünüm `theme.py` (koyu/açık renk takımları, Fusion paleti ve uygulama geneli stil sayfası), `icons.py` (temanın renkleriyle çizilen SVG çizgi simgeler), `nav_rail.py` (sol şerit), `sheet.py` (sağdan açılan sayfa), `home.py` (ana ekran ve yeni altyazı penceresi), `thumbs.py` (son projelerin küçük resimleri) ve `motion.py` (sayfa geçişlerindeki kısa sönme animasyonu) dosyalarındadır. Arayüz fontu Inter'dir (`ui/fonts`, SIL Open Font License 1.1, lisans metni `ui/fonts/OFL.txt`); yüklenemezse sistem fontu kullanılır. Şablon kartları ve şablon hazırlama penceresi `templates.py`'dedir. Altyazı listesi `cue_list.py`'dedir: satırları `cue_table.py`'deki modelden çizer, seçili satırın altına `line_panel.py`'deki ayrıntıları yerleştirir. Geri kalanı alanına göre karışım sınıflarındadır; `MainWindow` hepsinden türer:

| Dosya | İçerik |
|---|---|
| `window_project.py` | Video/proje açma, altyazı içe aktarma, kaydetme, otomatik kaydetme ve kurtarma, geri alma |
| `window_editing.py` | Seçili satırın ayrıntıları, zaman çizelgesi, olası atlanmış konuşmalar, kısaltma, sahne hizalama, konuşmacılar, sözlük, satır işlemleri, bul/değiştir |
| `window_jobs.py` | İş adımları (indirme, transkript, çeviri, dışa aktarma), işçi sinyalleri, iş kuyruğu |
| `window_tools.py` | Araçlar ve Yardım menüleri: ayarlar, tema, kurulum sihirbazı, yakma önizlemesi, hazırlık pencereleri |

## Lisans

Uygulamanın kodu [MIT lisansıyla](LICENSE) sunulur. Birlikte kullanılan parçaların kendi lisansları geçerlidir:

- **ffmpeg** (kurulum dosyasında, ayrı bir program olarak): GPL-3.0
- **PySide6 / Qt:** LGPL-3.0
- **Inter fontu:** SIL Open Font License 1.1 ([metin](src/otoaltyazi/ui/fonts/OFL.txt))
- **NLLB-200 modeli** (sonradan indirilir): CC-BY-NC 4.0, yalnızca ticari olmayan kullanım
- **`olcum/referans` altındaki metinler:** Google FLEURS ve AMI Meeting Corpus, CC-BY 4.0; altyazı biçimine dönüştürüldü
