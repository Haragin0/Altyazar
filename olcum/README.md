# Ölçüm seti

`otoaltyazi bench` komutu, uygulamanın transkript ve çeviri kalitesini bu klasördeki setle ölçer. Bir ayarı ya da modeli değiştirmeden önce ve sonra çalıştırıp sonuçları karşılaştırabilirsiniz.

## Hazırlama

```powershell
.\.venv\Scripts\python -m pip install -e ".[bench]"
.\.venv\Scripts\python scripts\olcum_seti_hazirla.py
```

Betik [Google FLEURS](https://huggingface.co/datasets/google/fleurs) test kümesinden (~720 MB indirme) İngilizce ve Türkçe için üçer "video" üretir: ardışık cümle kayıtları, aralarında yarım saniye sessizlikle tek bir ses dosyasında birleştirilir (toplam ~23 dakika). FLEURS kayıtlarının ses düzeyleri −20 ile −65 dBFS arasında değiştiği için her kaydın konuşma düzeyi −23 dBFS'e getirilir. Böylece gerçek videolarda olmayan ani düzey sıçramaları oluşmaz. Eşitlenmemiş bir kopyada (Aralık 2026, large-v3 toplu) WER İngilizcede %31,2'ye, Türkçede %21,2'ye çıktı. −45 dBFS'ten kısık kayıtlarda kelimelerin yarısına yakını kayboldu, −35 dBFS'ten yüksek kayıtlarda kayıp olmadı. Bu sonuç, kısık konuşmayı yükselten "kısık konuşma yükseltme" ayarının eklenmesine yol açtı; bu ayarla aynı kopyada WER %3,4 / %4,3 oldu. Yükseltmenin etkisini görmek için `bench --no-level` kullanın.

- Var olan sete dil eklemek: `--ekle ja`. Yalnızca o dilin öğeleri üretilir; öteki öğeler (ve eski sonuçlarla karşılaştırma) bozulmaz.
- Başka diller: `--diller en,tr,de`. En az iki dil gerekir; desteklenenler betiğin başındaki `FLEURS_CODES` listesindedir.
- Öğe ve cümle sayısı: `--oge 3 --cumle 20`.

### Ek setler

| Set | Betik | Ölçtüğü | Lisans, yer |
|---|---|---|---|
| **AMI** (3 toplantı, ilk 15'er dk) | `scripts\ami_seti_hazirla.py` (~130 MB) | Toplantı konuşması, kısa sözler ("Yeah."), örtüşen konuşmacılar. Elle yazılmış kelime zamanlarından söz satırları kurulur; dolgu sesleri (um, uh) çıkarılır. | CC BY 4.0; `set.json` içine `ami-…` öğeleri |
| **TED** (3 konuşma, ilk 10'ar dk) | `scripts\ted_seti_hazirla.py` (~60 MB, yt-dlp) | İnsan altyazısının satır bölme ve sınırları; Türkçe insan çevirisi. Altyazılar videonun başındaki tanıtım kadar kaydırılır (konuşma başlarına göre). TED altyazıları okunabilirlik için düzenlendiğinden WER'i yüksek çıkar; kelime doğruluğu için kullanmayın. | CC BY-NC-ND; yalnızca yerel: `yerel\set-ted.json` |
| **Anime** (kendi videolarınız) | `scripts\anime_seti_hazirla.py` | Elle zamanlanmış (ASS) çeviri altyazısı olan bölümler: kaçan satır, bağırma, satır bölme, uçtan uca chrF ve karakter adları (`terms`). Betik bölümleri numarasıyla eşleştirir; Re:Zero için ad listesi içerir, başka diziler için düzenleyin. | Kişisel; yalnızca yerel: `yerel\set-anime.json` |

`yerel\` klasörü git'e eklenmez: lisansı paylaşıma izin vermeyen ya da kişisel olan setler buraya yazılır.

## Çalıştırma

```powershell
.\.venv\Scripts\otoaltyazi bench                                  # varsayılan ayarlarla tam ölçüm
.\.venv\Scripts\otoaltyazi bench --whisper large-v3-turbo --sequential --label "turbo sıralı"
.\.venv\Scripts\otoaltyazi bench --nllb-model nllb-200-3.3B --cache   # yalnızca çeviriyi değiştir
.\.venv\Scripts\otoaltyazi bench --items fleurs-tr --no-translate     # yalnızca Türkçe konuşma tanıma
.\.venv\Scripts\otoaltyazi bench --report                         # kayıtlı ölçümleri yan yana göster
.\.venv\Scripts\otoaltyazi bench --no-repair --label "onarımsız"  # atlanan konuşmayı yeniden çözme
.\.venv\Scripts\otoaltyazi bench --chunk 20                       # toplu çözümlemede 20 sn'lik parçalar
.\.venv\Scripts\otoaltyazi bench --set olcum\yerel\set-anime.json --engine llm
.\.venv\Scripts\otoaltyazi bench --items ami- --no-translate       # yalnızca AMI öğeleri (önek)
.\.venv\Scripts\otoaltyazi bench --no-loud --no-phrases            # yüksek ses onarımı / ifade sınırı kapalı
```

Ortak sözlük (Düzen → Ortak sözlük) ölçümde de çevirmene verilir; sözlüğün etkisini ölçmek için ayar klasörünüzde (`OTOALTYAZI_HOME` ile ayrı bir klasör kullanabilirsiniz) `ortak_sozluk.json` dosyasını koyun ya da kaldırın.

Ölçüm, kendi ayar dosyanızdan değil **varsayılan ayarlardan** başlar; yalnızca model klasörü, ffmpeg yolu ve cihaz alınır. Böylece sonuçlar karşılaştırılabilir kalır. Sonuçlar `sonuclar\` klasörüne JSON olarak kaydedilir. `--cache` ile önceki transkriptler ve çeviriler önbellekten gelir. O zaman konuşma tanıma hızı ölçülmez, çeviri süresi de kısalır. Yalnızca çeviri motorunu değiştirdiğiniz ölçümlerde kullanın.

## Ölçütler

| Ölçüt | Anlamı |
|---|---|
| **WER / CER** | Kelime ve karakter hata oranı. Büyük/küçük harf, noktalama, kesme işareti ve `[köşeli parantez]` içindeki ses notları yok sayılır. Kesme işaretli ekler tek kelime sayılır ("Çin'in"). |
| **Başlangıç / Bitiş** | Her cümlenin ilk ve son kelimesinin zamanı ile referans zamanın farkı. Ortanca mutlak fark / ortalama fark. Eksi değer erken demektir. |
| **chrF (uçtan uca)** | Uygulamanın tanıdığı metinden yapılan çevirinin, insan çevirisine benzerliği (0–100). |
| **chrF (doğru metinden)** | Aynı çeviri motoru, doğru transkripti çevirince. İkisi arasındaki fark, tanıma hatalarının çeviriye maliyetidir. |
| **Kapsam: kaçan satır** | İnsan zamanlamalı satırlardan (kaynak referans, yoksa zamanlı çeviri referansı) hiç kelime tanınmayanların oranı. ASS'deki tabela, başlık, jenerik ve karaoke satırları ile `(Laughter)` gibi ses notları sayılmaz. |
| **Yüksek sesli / Kısa söz** | Kaçan satırın iki alt kümesi: öğede ses düzeyi en yüksek dörtte bir (bağırma) ve en çok 3 kelimelik, başka satırla örtüşmeyen sözler (yalnızca boşluklu dillerde). |
| **Fazla** | Hiçbir insan satırıyla örtüşmeyen altyazı (halüsinasyon, şarkı). |
| **Sınır (ort.)** | İnsan satır başına en yakın altyazı başının uzaklığı, ortanca. |
| **Kelime ortasından bölme** | Japoncada altyazı ve satır sınırlarının MeCab kelimelerinin içine düşme oranı (`[bench]` ekindeki fugashi + unidic-lite gerekir). Uygulamanın kullandığı BudouX'tan bağımsızdır. |
| **Adlar** | Öğenin `terms` listesindeki adların (ör. karakter adları), insan çevirisinde geçtikleri yerlerde çıktıda da geçme oranı (ekler serbest). |

**Bilinen sınırlar:**

- **Zamanlama referansı kısmen döngüsel:** FLEURS'ta kelime zamanı yok. Referans cümle sınırları her kaydın içindeki konuşmadan Silero VAD ile bulunur. Uygulamanın "VAD hizalama" seçeneği de aynı aracı kullandığı için bu ölçüt hizalamanın etkisini olduğundan iyi gösterebilir. Bağımsız bir doğrulama için elle zamanlanmış altyazısı olan kendi videolarınızı ekleyin.
- **Bitiş ölçütü kayıt sonundaki sessizlikten etkilenir:** referans bitişi, kaydın sonundaki kısık sesi (−40 ile −55 dB arası nefes ya da oda sesi) da konuşmaya katabiliyor. Bu yüzden İngilizcede bitişler olduğundan ~0,3–0,4 sn erken görünüyor. Kelime düzeyindeki kesin ölçüm için bkz. [docs/olcumler.md](../docs/olcumler.md), "Zorlamalı hizalama".
- **Sayı yazımı hata sayılır:** WER, "thirteen" ile "13" ya da "on üç" ile "13" farkını hata sayar. Modeller sayıları benzer yazdığı için bu, karşılaştırmayı pek etkilemez ama mutlak WER'i biraz yükseltir.
- **Bağlamsız çeviri:** FLEURS cümleleri birbirinden bağımsızdır. Bu yüzden bağlamdan yararlanan çeviri (DeepL bağlamı, sözlük, büyük dil modelleri) burada az ölçülür.
- **Uçtan uca chrF'in gürültüsü yüksek:** aynı transkriptte bile, altyazı satırlarının sınırları değişince sonuç ±1,5 puan oynayabilir. "Doğru metinden" sütunu daha kararlıdır.

## Kendi videolarınızı eklemek

Gerçek kullanımınıza benzeyen videolar en değerli ölçümü verir: konuşmalı içerik, müzik, birden çok konuşmacı ya da gürültü. `set.json` dosyasındaki `items` listesine bir öğe ekleyin. Yollar bu klasöre göredir ya da tam yol olabilir:

```json
{
  "id": "sunum-1",
  "media": "medya/sunum-1.mp4",
  "language": "tr",
  "reference": "referans/sunum-1.tr.srt",
  "translations": {"en": "referans/sunum-1.en.srt"},
  "source": "Kendi kaydım, 4 dk"
}
```

- **`reference`:** konuşmanın doğru metni. SRT, VTT ya da ASS altyazı dosyası olabilir; zamanlar başlangıç/bitiş ölçümünde kullanılır. Düz metin (`.txt`) de olur, ama o zaman zamanlama ölçülmez. Müzik ve alkış gibi sesleri `[köşeli parantez]` içine yazın; bunlar karşılaştırmada yok sayılır.
- **`translations`:** isteğe bağlıdır. Hedef dildeki insan çevirisi; satırların referansla birebir hizalı olması gerekmez.
- Seti yeniden hazırlamak (`olcum_seti_hazirla.py`) yalnızca `fleurs-` ile başlayan öğeleri yeniler; kendi öğeleriniz korunur.

`medya\` ve `kaynak\` klasörleri büyük olduğu için git'e eklenmez; betikle yeniden üretilebilir.

## Lisans

AMI Meeting Corpus [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) lisanslıdır: Carletta ve ark., "The AMI Meeting Corpus", 2005. TED konuşmaları ve altyazıları CC BY-NC-ND 4.0'dır; yalnızca yerel ölçümde kullanılır, depoya eklenmez.

FLEURS verileri [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/) lisanslıdır: Conneau ve ark., "FLEURS: Few-shot Learning Evaluation of Universal Representations of Speech", 2022. Referans altyazılar ve ses dosyaları bu verilerden türetilmiştir.
