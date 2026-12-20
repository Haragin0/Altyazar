# Kalite ölçümü

`otoaltyazi bench` komutu transkript ve çeviri kalitesini sabit bir setle ölçer. Set, Google FLEURS'tan İngilizce ve Türkçe okunmuş ~23 dakikalık cümlelerden oluşur. Hazırlama ve kendi videolarınızı ekleme için bkz. [olcum/README.md](../olcum/README.md).

Varsayılanlar bu ölçümlerle seçildi (RTX 3060):

| Ayar | WER (en / tr) | Başlangıç farkı, ortanca (en / tr) | Hız |
|---|---|---|---|
| large-v3-turbo, sıralı (eski varsayılan) | %3,4 / %5,1 | 390 / 346 ms | 42× |
| large-v3-turbo, toplu | %3,2 / %9,3 (Türkçede konuşmanın bir kısmını atlıyor) | 385 / 355 ms | 83× |
| large-v3, sıralı | %3,4 / %4,0 | 542 / 393 ms | 15× |
| **large-v3, toplu + VAD hizalama (yeni varsayılan)** | **%3,4 / %4,0** | **82 / 46 ms** | **39×** |

- **Türkçe hata:** yeni varsayılan, eski varsayılanla neredeyse aynı hızda ve Türkçede %22 daha az hata yapıyor. Turbo model toplu çözümlemede Türkçe konuşmanın bir kısmını atladığı için turbo hep sıralı çalışır.
- **Zamanlama:** hizalama olmadan altyazılar konuşmadan ortalama 0,7 sn önce başlıyordu. Hizalamayla Türkçe cümle başlangıçlarının tamamı, İngilizcenin %84'ü ±300 ms içinde. Referans zamanlar da aynı VAD aracıyla bulunduğundan bu sayı iyimserdir.
- **Çeviri (chrF, doğru metinden en→tr / tr→en):** NLLB 1.3B 66,4 / 70,7; NLLB 3.3B 67,0 / 71,5. Fark, ölçümün gürültüsünden küçük; 3.3B 1,2–1,6 kat yavaş. Bu yüzden varsayılan 1.3B kaldı.
- **Yerel dil modeli (Aralık 2026, aynı ölçüt):**

  | Motor | chrF en→tr | chrF tr→en | Süre (en→tr / tr→en) |
  |---|---|---|---|
  | NLLB 1.3B | 66,4 | 70,7 | 4–5 sn |
  | NLLB 3.3B | 67,0 | 71,5 | |
  | **Hy-MT3-7B Q4_K_M** | **69,6** | 70,4 | 31 / 20 sn |
  | Qwen3.5-9B Q4_K_M | 66,6 | 69,4 | 31 / 20 sn |

  - Hy-MT3, İngilizceden Türkçeye çeviride NLLB 1.3B'den 3,2 puan iyi; bu, 1.3B ile 3.3B arasındaki farkın beş katı. Türkçeden İngilizceye fark yok.
  - Birim birim çeviri (blok yerine) aynı sonucu verdi: 69,8 / 70,8.
  - Genel amaçlı Qwen3.5-9B, NLLB'yi geçemedi.
  - FLEURS cümleleri birbirinden bağımsız olduğu için bağlamın faydası bu sette ölçülmüyor.
- **Türkçeye özel konuşma tanıma (Aralık 2026):** üç kat büyük bir Türkçe set kullanıldı: öğe başına 60 cümle, 41 dakika, ~3000 kelime. Komut: `scripts\olcum_seti_hazirla.py --cumle 60 --klasor <başka klasör>`.

  | Model (toplu + VAD hizalama) | WER tr | CER tr | WER en (10,7 dk) | Hız |
  |---|---|---|---|---|
  | large-v3 | %5,3 | %1,9 | %3,8 | 35× |
  | **Bitig large 1.0** (`turkish-sa-asr/bitig-large-v1.0-ct2`) | **%4,1** | **%1,2** | %3,5 | 36× |
  | Bitig, sıralı çözümleme | %6,8 (tek öğe; large-v3 %4,2) | | | 13× |

  - **Sonuç:** Bitig, Türkçe için ince ayarlı bir large-v3 (Apache-2.0). Üç öğenin hepsinde daha iyi ya da eşit; atlanan kelimeler belirgin azaldı. Zamanlama ve hız değişmedi. İngilizcede bozulma görülmedi, ama yalnızca Türkçe ile eğitildi; başka dillerde large-v3 kullanın.
  - **Çözümleme kısıtı:** Bitig zaman belirteçleri olmadan eğitildiği için sıralı çözümlemede bozuluyor. Uygulama bu modeli ayar ne olursa olsun toplu çözümlemeyle çalıştırır.
  - **Neden varsayılan değil:** yalnızca Türkçe videolar için öneriliyor. Sihirbaz, videoların dili Türkçe seçilince bu modeli önerir.
  - **Elenen adaylar:** Kashgari daha iyi görünüyor ama lisansı yalnızca araştırma amaçlı. Qwen3-ASR Türkçe kelime zamanı vermiyor.
  - **Müzikli videolarda da en iyisi:** aşağıdaki müzikli sette Türkçe WER large-v3'te %7,6, Bitig'de %5,7.
  - **Sınır:** FLEURS okunmuş, temiz konuşmadır. Yazarın ölçümünde Bitig meclis kayıtlarında large-v3 ile aynı düzeyde, haber kayıtlarında biraz daha iyi. Bağlantılı konuşmada fark daha büyük: 14 dakikalık İngilizce bir oyun videosunda DeepL çevirisi referans alındığında chrF, Hy-MT3'te 77,7, NLLB'de 65,6 çıktı. NLLB kısa ünlemlerde 36 satıra uydurma diyalog tireleri ekledi ("- Tamam, tamam."), Hy-MT3 hiç eklemedi.
- **Kısık konuşma:** Whisper, −45 dBFS'ten kısık konuşmanın yarısına yakınını atlıyor. Bu yüzden düzeyleri eşitlenmemiş bir set kopyasında WER %31,2 / %21,2'ye çıktı.
  - Uygulama artık kısık konuşma bölgelerini çözümlemeden önce −23 dBFS'e yükseltiyor; aynı kopyada WER %3,4 / %4,3'e indi.
  - Normal düzeydeki ses değişmiyor: eşitlenmiş sette sonuç aynı kaldı. Gürültü eklenmiş bir kopyada da uydurma kelime artmadı.
  - Bedeli yaklaşık %10 yavaşlama (39× yerine 34–37×).
  - **Ayarlar → Transkript → Kısık konuşmayı yükselt** ile kapatılabilir.
- **Atlanan konuşmanın onarımı (Aralık 2026):** toplu çözümlemede Whisper bazen ~30 sn'lik bir parçanın ortasında metni bitiriyor. Parçanın geri kalanındaki bir iki cümle sessizce kayboluyordu; tek bir öğede 17–28 kelime gidiyordu.
  - **Çözüm:** uygulama artık konuşma olduğu hâlde (VAD) en az 2 sn hiç kelime çıkmamış aralıkları bulup yalnızca onları yeniden çözüyor. Bu bölgelerde müzik de olabileceği için onarımda güven eşiği daha sıkı.
  - **Sonuç:** geniş Türkçe sette WER %5,3 → %4,7. Müzikli sette İngilizce %4,2 → %3,5, Türkçe %8,4 → %7,6. Temiz küçük sette boşluk yoktu, sonuç değişmedi. Eklenen (uydurma) kelime sayısı artmadı.
  - **Kapatma:** ölçümde `bench --no-repair`, ayar dosyasında `repair_gaps`.
  - **Denenip bırakılan:** parçaları kısaltmak (`--chunk 20/15`) kayıpları azaltıyor ama cümleleri bölüyor. Temiz Türkçede WER %4,0 → %5,3 / %7,2 oldu; varsayılan 30 sn kaldı.
- **Müzikten konuşma ayırma (Demucs vb., Aralık 2026): eklenmedi.** Altı FLEURS öğesinin altına FreePD'den (CC0) altı fon müziği karıştırıldı. Müzik düzeyleri konuşmanın 12 dB (tipik) ve 6 dB (yüksek) altı. Ayrıştırma `audio-separator` ile yapıldı. WER (en / tr, onarım açık):

  | Ayrıştırma | Müzikli | Temiz | Hız (RTX 3060) |
  |---|---|---|---|
  | yok | %3,5 / %7,6 | %3,4 / %4,0 | |
  | MelBand RoFormer (Kim) | %3,7 / %6,9 | %3,5 / %5,0 | 9× |
  | htdemucs_ft | %5,9 / %9,9 | | 5× |
  | UVR MDX-Net Voc FT | %5,7 / %7,2 | | 13× |

  - **Sonuç:** en iyi ayırıcı yalnızca müzikli Türkçede küçük bir kazanç sağladı (~1000 kelimede ~7 kelime, gürültü sınırında). Temiz konuşmada Türkçe hatayı %4,0'tan %5,0'e çıkardı; Demucs her durumda kötüleştirdi.
  - **Bedeli:** ~3,7 GB ayrı bir PyTorch ortamı ve 1 saatlik video başına ~7 dk.
  - **Daha iyi yol:** müzikli Türkçe videolarda Bitig modeli (%5,7) ayrıştırmadan daha iyi sonuç veriyor.
  - **Ölçülmeyen:** sözlü şarkılar ve gerçek videolar. Ayırıcı şarkı sözlerini de konuşma olarak tutar.
- **Zorlamalı hizalama (wav2vec2/MMS, Aralık 2026): eklenmedi.**
  - **İngilizce bitiş farkının kaynağı:** FLEURS setinde İngilizce cümle sonları referanstan ortanca ~340 ms erken görünüyordu. Bu fark ölçümden geliyor: aradaki ses −40 ile −55 dB'de, yani sessizlik ya da nefes. Referans bunu da konuşmaya katıyor.
  - **Kesin zamanlı sentetik set:** kelime düzeyinde doğru referans için aynı cümleler Windows konuşma sentezi ile seslendirildi (Zira / Tolga, 6 öğe, ~2000 kelime). Sentez her kelimenin sesteki başlangıcını bildiriyor; sesin gerçek başlangıcıyla farkı 15–20 ms.

    | | Kelime başı, ortanca (ort. sapma) | ≤200 ms | Cümle sonu, ortanca | Sonların ≤200 ms'si |
    |---|---|---|---|---|
    | İngilizce | 155 ms (−176 ms) | %67 | 126 ms (+119 ms) | %98 |
    | Türkçe | 100 ms (−117 ms) | %91 | 130 ms (+110 ms) | %100 |

  - **Değerlendirme:** altyazının görünüp kaybolduğu anlar (duraklamalardaki cümle başı ve sonları) zaten isabetli. Sonlardaki ~0,1 sn gecikme kasıtlı bekleme payıdır. Cümle içi kelimeler Whisper'da 0,1–0,15 sn erken; bu yalnızca aynı cümlenin iki satırı arasındaki geçişi o kadar öne alır, akan konuşmada fark edilmez.
  - **Bedeli:** hizalayıcıların hepsi PyTorch gerektiriyor (~3,7 GB ayrı ortam) ve her dil için ayrı model istiyor. Tek çok dilli seçenek olan MMS'in lisansı ticari kullanıma kapalı (CC-BY-NC 4.0).

- **Konuşmacı ayrımı (sherpa-onnx, Aralık 2026): eklendi.**
  - **Yöntem:** pyannote segmentation-3.0 (MIT) konuşma bölgelerini bulur. Her parçanın ses izini bir gömme modeli çıkarır, kümeleme de aynı kişinin parçalarını birleştirir. PyTorch gerekmez.
  - **Veri:** iki tür kayıt kullanıldı, toplam 80 dk:
    - 6 yapay sohbet (LibriSpeech, sırayla konuşan 2/3/4 kişi, ~4 dk);
    - 3 AMI toplantısı (4 kişi, örtüşmeli konuşma, 14–25 dk).
  - **Ölçüt:** hatalı etiketlenen sürenin oranı (DER, 0,25 sn pay).
  - **Gömme modelleri (konuşmacı sayısı verildiğinde):**

    | Model | Sohbet | Toplantı | Hız (Ryzen 5 5500) |
    |---|---|---|---|
    | **3D-Speaker CAM++ (Apache-2.0)** | %2,7 | **%12,0** | **10–12×** |
    | 3D-Speaker ERes2Net | %2,6 | %13,2 | 5× |
    | WeSpeaker ResNet34 | %2,7 | %12,9 | 6× |
    | NeMo TitaNet-S | %2,6 | %13,8 | 10× |

  - **Otomatik sayımın eşiği (CAM++):**

    | Eşik | Sohbet: DER, bulunan kişi | Toplantı: DER, bulunan kişi |
    |---|---|---|
    | 0,5 (sherpa varsayılanı) | %20,2, 2 kişiye 2–3, 3–4 kişiye 5–13 | %44,5, 4 kişiye 34–49 |
    | 0,8 | %4,5 | %19,0, 8–10 |
    | **0,9 (seçilen)** | **%2,7, hepsi doğru** | **%16,4, 5–7** |
    | 1,0 | %7,4, kişiler birleşmeye başlıyor | %12,1, 4–5 |
    | 1,1 | %31,2 | %19,8 |

    Fazladan bulunan konuşmacıyı düzeltmek, birleşmiş iki kişiyi ayırmaktan kolay olduğu için 0,9 seçildi.
  - **Kaçan konuşma:** %2,5–7, ayrımdan değil konuşma bölgesi tespitinden geliyor. Kelimeler zaten Whisper'dan geldiği için bu kayıp altyazıyı etkilemiyor; kelimeler en yakın konuşmacıya atanıyor.
  - **Ölçülmeyen:** veri İngilizce. Türkçe ve müzikli kayıtlar ölçülmedi. Ses izleri dilden büyük ölçüde bağımsız olsa da sonuç farklı çıkabilir.

- **Japonca / anime (Aralık 2026):** kişisel bir set kullanıldı: Re:Zero Break Time 4. sezon 8–16. bölümler (23 dk, 398 satır). Referans, bölümlerin elle zamanlanmış Türkçe insan çevirisidir; Japonca referans yoktur. Bu yüzden kelime hatası değil, aşağıdakiler ölçüldü. Ayrıntılar ve öteki ölçütler için bkz. [olcum/README.md](../olcum/README.md).
  - **Kaçan satır:** hiç kelime tanınmayan insan satırı.
  - **Kelime ortasından bölme:** altyazı sınırının MeCab kelimesinin içine düşmesi.
  - **Sınır:** insan satır başına en yakın altyazı başının uzaklığı.
  - **chrF:** uçtan uca Türkçe çeviri.
  - **Adlar:** insan çevirisindeki karakter adlarının çıktıda da geçmesi.

  | Ayar | Kaçan satır | Kelime ortasından bölme | Sınır | chrF ja→tr | Adlar |
  |---|---|---|---|---|---|
  | Önceki sürüm (large-v3, NLLB) | %4,5 | %33,5 | 570 ms | 32,5 | %26 |
  | Bu sürüm, varsayılanlar (large-v3, NLLB) | %2,3 | %4,4 | 580 ms | 34,1 | %40 |

  - **Satır bölme:** Whisper Japoncada noktalama koymuyor ve parçaları çoğu kez tek karakter; eskiden satırların üçte biri kelime ortasından bölünüyordu (サ|テラ, 思|いやり). İfade sınırları (BudouX), kinsoku kuralları ve cümle sonu çıkarımı bunu %4'e indirdi. Whisper'ın kelime zamanlaması yüzünden bir adın ilk hecesi önceki duraklamaya yapışınca (エ|キドナ) o hece sonraki kelimenin önüne alınıyor. Bölme düzelince çeviri de iyileşti: NLLB chrF 32,5 → 33,6 (bağırma onarımıyla birlikte 34,1).
  - **Bağırma:** Silero VAD anime bağırmalarını, eşiği 0,2'ye indirince bile konuşma saymıyor; Whisper aynı klibi VAD'sız doğru yazıyor. Uygulama artık konuşma kadar yüksek sesli ama VAD'ın saymadığı bölgeleri (en az 0,2 sn) VAD'sız ayrıca çözüyor. Halüsinasyona karşı güven eşikleri sıkı. Kaçan satır: large-v3'te %4,5 → %2,3. FLEURS'ta WER değişmedi, fazla satır artmadı.
  - **Çeviri:** FLEURS ja→tr'de (okunmuş haber cümleleri) de Hy-MT3 önde: chrF NLLB 49,8, Hy-MT3 57,0.
  - **Denenip bırakılan:** yerel dil modeline "konuşma dili, ünlemleri koru" istemi eklemek (46,8 → 46,6, fark yok; model kendi şablonunda kaldı).
- **İngilizce kısa sözler ve satır bölme (Aralık 2026):**
  - **Kısa sözler:** AMI toplantı kayıtlarında (3 toplantı, 45 dk, elle yazım) başka konuşmayla örtüşmeyen 1–3 kelimelik sözlerin ("Yeah.", "Okay.") %25'i kaçıyordu. Kaçanların 24/31'ini VAD konuşma saymamış; karışık toplantı sesinde uzaktaki konuşmacılar kısık kalıyor.
    - Yüksek ses onarımının en kısa bölge süresi 0,4 → 0,2 sn yapıldı: kaçan kısa söz %25,4 → %22,9. FLEURS ve anime setinde fazla satır artmadı.
    - **Denenip bırakılan:** VAD eşiğini düşürmek (0,35 / 0,25: %27 / %30, daha kötü); onarım klibine daha geniş bağlam vermek (yandaki konuşmayı yazıyor); sıralı çözümleme (%32,8); 15 sn'lik parçalar (%29,5).
    - Kalan kaçaklar düşük sesli ve VAD'ın duymadığı sözler. Bunlar için arayüzdeki "olası atlanmış konuşma" işaretleri ve "Bu aralığı yeniden çöz" var.
  - **Satır bölme:** TED konuşmalarının insan altyazılarıyla (3 konuşma, 30 dk) karşılaştırıldı. Duraklama eşiği, en uzun süre ve kısa cümle birleştirme için 36 ayar denendi. En iyisi varsayılandan yalnızca 0,005 F iyi (gürültü düzeyinde); kurallar değişmedi. Altyazı başlarının ortancası insan altyazısından 0,3 sn uzakta. Okuma hızı ortancası insanınkine yakın: 17–18,5 krk/sn, insanlarda 17–19,6.
  - **Olası atlanmış konuşma işaretleri:** dakikada 1–2 işaret çıkıyor ve bunların %25–40'ı gerçek konuşma. Kaçan insan satırlarının ise yaklaşık üçte birini kapsıyorlar. Düşük eşikli ikinci bir VAD işaret sayısını iki katına çıkarıp yalnızca birkaç kaçak daha buldu; eklenmedi.
  - **İşaretleri ses sınıflandırıcıyla ayıklama (Aralık 2026):** 9 anime bölümü ve 3 TED konuşmasında 84 işaret, insan altyazılarıyla karşılaştırıldı.
    - **Etiket:** işaretin çakıştığı insan satırının konuşmasının yarısından azı transkriptte varsa "gerçek kaçırma" sayıldı. Bu ölçüyle 84 işaretin 7'si gerçek kaçırmaydı. Kalanlar müzik, efekt ve TED'de seyirci kahkahasıydı. "(Laughter)" gibi ses betimleri ve çeviri emeği satırları konuşma sayılmadı.
    - **Sonuç:** öne çıkan işaret 84'ten 27'ye indi. 7 gerçek kaçırmanın 5'i bu 27'nin içinde kaldı. Geri plana düşen ikisi yoğun müzik altındaki tek kelimelik sözlerdi ("Tabii.", "Ahmak."). Bu yüzden düşük puanlılar silinmiyor, yalnızca soluk gösteriliyor.
    - **Puan:** konuşma sınıflarının en yükseği eksi kahkaha sınıflarının en yükseği; eşik 0,015. Eşik ilk ölçümde 0,02 idi; ses zaman damgasına göre çözülmeye başlayınca (aşağıda) bir gerçek kaçırmanın puanı 0,025'ten 0,017'ye indi. 0,015 iki zaman çizelgesinde de 5/7 veriyor. Sınıflandırıcı seyirci kahkahasına da "Speech" olasılığı veriyordu, kahkahayı düşmek ayrımı (AUC) 0,62'den 0,74'e çıkardı.
    - **Bölgenin iki yanından 0,2 sn alınıyor.** Daha geniş pay (0,5 sn, en az 2 sn ya da kayan 1 sn'lik pencereler) komşu konuşmayı da içeri alıp çok daha fazla işareti öne çıkardı.
    - **Ölçülmeyen:** daha büyük CED modelleri (small 96 MB, base 369 MB).
- **Ekran kartı olmadan (Aralık 2026):** `fleurs-tr-1` (4 dk 46 sn Türkçe), `--device cpu`, AMD Ryzen 5 5500 (6 çekirdek, 65 W masaüstü işlemcisi), toplu çözümleme, int8. Dizüstü işlemcilerinde, özellikle pille, süreler uzar.

  | Model | Süre | Hız (gerçek zamana göre) | 1 saatlik video | WER | Satır başı (ortanca) |
  |---|---|---|---|---|---|
  | small | 74 sn | 3,9× | ~15 dk | %16,6 | 46 ms |
  | medium | 201 sn | 1,4× | ~42 dk | %9,3 | 101 ms |
  | **large-v3-turbo** | **213 sn** | **1,35×** | **~45 dk** | **%6,7** | **46 ms** |
  | large-v3 | 346 sn | 0,8× | ~73 dk | %6,4 | 46 ms |
  | large-v3, GPU (RTX 3060, float16) | 14 sn | ~20× | ~3 dk | %4,3 | 46 ms |

  - Turbo, medium kadar hızlı ama large-v3'e yakın doğrulukta; kurulum sihirbazı GPU yoksa onu önerir. small seçenek olarak kalır.
  - large-v3 işlemcide int8 çalıştığı için GPU'daki float16'dan biraz daha çok hata yapıyor (%6,4 / %4,3).
  - Dört modelde de kaçan satır yok. Tek öğe ölçüldü; sıralama net, yüzdeler yaklaşık.
- **Dile özel modeller: Almanca, Fransızca, Çince (Aralık 2026):** FLEURS'tan dil başına 3 öğe (60 cümle, ~11–13 dk), uygulamanın varsayılan ayarlarıyla (toplu çözümleme). Adaylar sıralı çözümlemeyle de ölçüldü; hiçbiri sıralıda daha iyi değildi.

  | Dil | large-v3 | Aday | Aday, sıralı |
  |---|---|---|---|
  | Almanca (WER) | **%5,5** | primeline/whisper-large-v3-german: %7,8 | %8,8 |
  | Fransızca (WER) | %5,9 | bofenghuang/whisper-large-v3-french: %5,4 | %5,7 |
  | Çince (CER) | %6,3 | BELLE-2/Belle-whisper-large-v3-zh-punct: %6,0 | %6,2 |

  - **Almanca, eklenmedi:** hataların çoğu yazım farkı: ß yerine İsviçre yazımıyla "ss" (weisser, grösste, heisst) ve yazıyla sayılar (1988 → "neunzehnhachtundachtzig"). Almanya ve Avusturya altyazısında ikisi de yanlıştır; bunlara "Island → Idland" gibi gerçek hatalar da ekleniyor.
  - **Fransızca, eklenmedi:** fark 1.300 kelimede ~6 kelime. Aday bazı yerleri düzeltiyor (Chișinău, "dûment comptée", "États-Unis"), bazı yerlerde yeni hatalar yapıyor ("charpente → charmante", "grondements → grands 2 mots oui"). Bu küçük sette fark anlamlı değil.
  - **Çince, şimdilik eklenmedi:** karakter hatası farkı küçük. Belle'nin asıl artısı noktalama (100 karakterde 8 işaret, large-v3'te 1,4): satırlar cümle sınırlarından bölünüyor, satır başlarının insan satırına uzaklığı (ortanca) 72–165 ms'den 50–58 ms'ye iniyor ve metin Geleneksel Çinceye kaymıyor. Sayıları Çince rakamla yazıyor (1967 → 一九六七).
  - **Yan bulgu:** Çincede large-v3 sıralı çözümlemede daha az karakter hatası yaptı (%4,9), ama hemen hiç noktalama koymadı (0,3) ve satır başları kötüleşti (165–340 ms); varsayılan değiştirilmedi. Çincede kelime bazlı "Başlangıç" ölçütü large-v3 için 2,6–4,3 sn çıkıyor: noktalamasız uzun bölümlerde ilk karakter metindeki daha önceki aynı karakterle eşleşiyor. Satır başları (Sınır) iyi olduğu için gerçek bir zamanlama hatası değil.
- **Sesin zaman damgasına göre çözülmesi (Aralık 2026):**
  - **Hata:** anime setindeki 9 bölümün hepsinde (mp4 içinde AAC ya da Opus) ilk ses paketinden sonra 42–84 ms'lik zaman boşluğu var; kap bunu ilk paketin süresini uzun yazarak saklıyor. faster-whisper'ın ses çözücüsü örnekleri art arda eklediği için bu dosyalarda bütün transkript videoya göre 42–91 ms erken çıkıyordu. Zaman damgasına göre çözen "Bu aralığı yeniden çöz" ise eklediği satırları kalandan o kadar geç yerleştiriyordu.
  - **Düzeltme:** ses artık her yerde (transkript, dil tespiti, konuşmacı ayrımı, aralık çözme, ses sınıflandırma, dalga formu) zaman damgasına göre çözülüyor; boşluklar sessizlikle dolduruluyor, 2 ms'den küçük oynamalar yok sayılıyor. Transkript ve dalga formu önbelleğinin sürümü değişti: eski önbellek kullanılmaz, bir kez yeniden çözülür. Daha önce kaydedilmiş projelerin zamanları kendiliğinden değişmez.
  - **Ölçüm** (altyazı başı ile en yakın insan satırı başı arasındaki işaretli fark, ortanca): boşluksuz bir bölümde (webm) insan altyazısı bizimkinden 206 ms önce başlıyor. Boşluklu 9 bölümde eski çözücüyle bu fark 100 ms'ydi, yenisiyle 200 ms. Yani insan zamanlaması kap zamanını izliyor; eskisi yalnızca ses erken okunduğu için yakın görünüyordu. Boşluksuz örnek tek bölüm (22 satır).
